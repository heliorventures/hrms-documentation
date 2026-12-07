"""Actual isolated PostgreSQL fleet rehearsal; creates only a new owned destination."""
import hashlib
import json
import os
import re
from pathlib import Path
import secrets
import socket
import sys
import time
from fleet_backup import (BackupError, canonical, check_database_name, check_inventory, check_restorable, check_restore_target,
                         command, digest, fail, mirror_for, private_file, safe_child, utcnow,
                         validate_run_id, verify_artifacts, write_json)
from pg_backend import Session, SqlError, fingerprint, ident, literal, pg_env, ROLE_SECURITY, schema_fingerprint

INITDB_MEMBERSHIPS={('pg_read_all_settings','pg_monitor'),('pg_read_all_stats','pg_monitor'),
                    ('pg_stat_scan_tables','pg_monitor')}

def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


def role_ddl_without_memberships(sql, existing_role=None):
    # Tokenize pg_dumpall SQL so a semicolon/GRANT inside a quoted comment,
    # configuration or role name never becomes executable statement structure.
    output=[]; start=0; index=0; state=None; escaped=False
    while index < len(sql):
        char=sql[index]; following=sql[index:index+2]
        if state=='line':
            if char=='\n': state=None
        elif state=='block':
            if following=='*/': state=None; index+=1
        elif state in ("'",'"'):
            if escaped and char=='\\': index+=1
            elif char==state:
                if following==state*2: index+=1
                else: state=None
        elif following=='--': state='line'; index+=1
        elif following=='/*': state='block'; index+=1
        elif char in ("'",'"'):
            state=char
            escaped=char=="'" and index>0 and sql[index-1] in 'Ee' and (index<2 or not (sql[index-2].isalnum() or sql[index-2]=='_'))
        elif char==';':
            statement=sql[start:index+1]
            significant=re.sub(r'\A(?:\s|--[^\n]*(?:\n|$)|/\*.*?\*/)*','',statement,flags=re.DOTALL)
            create=re.fullmatch(r'CREATE\s+ROLE\s+("(?:[^"]|"")*"|[^\s;]+)\s*;',significant,re.IGNORECASE)
            created_role=None
            if create:
                token=create.group(1)
                created_role=token[1:-1].replace('""','"') if token.startswith('"') else token.lower()
            if not re.match(r'GRANT\b',significant,re.IGNORECASE) and not (existing_role is not None and created_role==existing_role):
                output.append(statement)
            start=index+1
        index+=1
    if state not in (None,'line'):
        fail('INCOMPLETE_RESTORE_ROLE_SQL_FORMAT')
    output.append(sql[start:])
    return ''.join(output)


def replay_memberships(session, proof):
    pending=[]
    for membership in proof['memberships']:
        if any(any(ord(c)<32 or ord(c)==127 for c in membership[key]) for key in ('role','member','grantor')):
            fail('INCOMPLETE_RESTORE_ROLE_NAME_FORMAT')
        if ((membership['role'],membership['member']) in INITDB_MEMBERSHIPS
                and membership['grantor']==proof['bootstrapRole']):
            continue  # initdb recreates these under the preserved bootstrap identity.
        pending.append(membership)
    authorized=set()
    while pending:
        progressed=False
        for membership in pending[:]:
            grantor=membership['grantor']; role=membership['role']
            if grantor!=proof['bootstrapRole'] and (role,grantor) not in authorized:
                continue
            options=', '.join(label+' '+str(bool(membership[key])).upper() for label,key in
                              [('ADMIN','admin_option'),('INHERIT','inherit_option'),('SET','set_option')])
            session.execute('BEGIN; SET LOCAL ROLE '+ident(grantor)+'; GRANT '+ident(role)+' TO '+ident(membership['member'])+' WITH '+options+' GRANTED BY '+ident(grantor)+'; COMMIT')
            if membership['admin_option']:
                authorized.add((role,membership['member']))
            pending.remove(membership); progressed=True
        if not progressed:
            fail('INCOMPLETE_RESTORE_ROLE_GRANTOR_DEPENDENCY')


def require_permission_denial(error):
    if not isinstance(error, SqlError) or error.sqlstate != '42501':
        fail('INCOMPLETE_RESTORE_DENIAL_SQLSTATE')


def validate_restore_checks(config, proofs):
    available = {p['database']['name']: {(r['schema'], r['name']) for r in p['security']['relations']} for p in proofs}
    if not config.get('verification'):
        fail('INCOMPLETE_RESTORE_REPRESENTATIVE_CHECKS')
    for check in config['verification']:
        check_database_name(check['database'])
        relations = available.get(check['database'], set())
        for kind in ('positiveRead', 'deniedRead', 'deniedWrite'):
            if tuple(check[kind]) not in relations:
                fail('INCOMPLETE_RESTORE_CHECK_RELATION_MISSING')
        if check.get('notificationConflict') and (check['notificationConflict'], 'automated_notification_occurrence') not in relations:
            fail('INCOMPLETE_RESTORE_CHECK_RELATION_MISSING')


def smoke_checks(config, connection, deadline):
    checks = config.get('verification')
    if not checks:
        fail('INCOMPLETE_RESTORE_REPRESENTATIVE_CHECKS')
    outcomes = []
    for check in checks:
        if set(check) - {'database', 'role', 'positiveRead', 'deniedRead', 'deniedWrite', 'notificationConflict'}:
            fail('INCOMPLETE_RESTORE_CHECK_FORMAT')
        with Session(check['database'], pg_env(connection), deadline) as s:
            schema, table = check['positiveRead']
            s.execute('BEGIN; SET LOCAL ROLE ' + ident(check['role']))
            s.execute('SELECT count(*) FROM ' + ident(schema) + '.' + ident(table))
            s.execute('ROLLBACK')
        denied_schema, denied_table = check['deniedRead']
        # Error terminates only this psql session; transaction is rolled back on disconnect.
        try:
            with Session(check['database'], pg_env(connection), deadline) as s:
                s.execute('BEGIN; SET LOCAL ROLE ' + ident(check['role']))
                s.execute('SELECT count(*) FROM ' + ident(denied_schema) + '.' + ident(denied_table))
        except BackupError as exc:
            require_permission_denial(exc)
        else:
            fail('INCOMPLETE_RESTORE_DENIED_READ_ALLOWED')
        denied_schema, denied_table = check['deniedWrite']
        try:
            with Session(check['database'], pg_env(connection), deadline) as s:
                s.execute('BEGIN; SET LOCAL ROLE ' + ident(check['role']))
                s.execute('DELETE FROM ' + ident(denied_schema) + '.' + ident(denied_table) + ' WHERE false')
        except BackupError as exc:
            require_permission_denial(exc)
        else:
            fail('INCOMPLETE_RESTORE_DENIED_WRITE_ALLOWED')
        if check.get('notificationConflict'):
            schema = check['notificationConflict']
            table = ident(schema) + '.automated_notification_occurrence'
            columns = ['id', 'tenant_id', 'event_type', 'employee_id', 'event_date',
                       'recipient_user_id', 'notification_id', 'created_at']
            with Session(check['database'], pg_env(connection), deadline) as s:
                row = s.json('SELECT row_to_json(x) FROM (SELECT ' + ','.join(columns) + ' FROM ' + table + ' LIMIT 1) x')
                s.execute('BEGIN; SET LOCAL ROLE ' + ident(check['role']))
                values = ','.join('NULL' if row[c] is None else literal(row[c]) for c in columns)
                s.execute('INSERT INTO ' + table + ' (' + ','.join(columns) + ') VALUES (' + values + ') ON CONFLICT (tenant_id,event_type,employee_id,event_date,recipient_user_id) DO NOTHING RETURNING id')
                s.execute('ROLLBACK')
        outcomes.append({'database': check['database'], 'role': check['role'], 'positiveRead': 'PASSED',
                         'deniedRead': 'PASSED', 'deniedWrite': 'PASSED', 'notificationConflict': 'PASSED' if check.get('notificationConflict') else 'NOT_REQUESTED'})
    if not any(c.get('notificationConflict') for c in checks):
        fail('INCOMPLETE_RESTORE_NOTIFICATION_CHECK')
    return outcomes


def restore(inventory_path, run_id, destination):
    start = time.monotonic()
    config = check_inventory(json.loads(private_file(inventory_path).read_text(encoding='utf-8-sig')), Path(inventory_path).parent, for_restore=True)
    validate_run_id(run_id)
    destination = Path(destination).absolute()
    check_restore_target(destination, config['systemIdentifier'], 'NEW_CLUSTER_NOT_INITIALIZED')
    if destination != destination.resolve() or destination.parent.is_symlink() or not destination.parent.is_dir():
        fail('INCOMPLETE_TARGET_PARENT')
    deadline = start + int(config.get('deadlineSeconds', 3600))
    destination.mkdir(mode=0o700)
    owner = destination / '.hrms-isolated-restore'
    owner.write_text(run_id, encoding='ascii'); owner.chmod(0o600)
    artifacts = destination / 'artifacts'; artifacts.mkdir(mode=0o700)
    mirror = mirror_for(config['remote'], deadline)
    mirror.get('runs/' + run_id + '/manifest.json', artifacts / 'manifest.json')
    mirror.get('runs/' + run_id + '/CAPTURE_COMPLETE', artifacts / 'CAPTURE_COMPLETE')
    manifest = json.loads((artifacts / 'manifest.json').read_text())
    check_restorable(manifest)
    if manifest['runId'] != run_id or manifest['sourceSystemIdentifier'] != str(config['systemIdentifier']):
        fail('INCOMPLETE_TARGET_MANIFEST_IDENTITY')
    if (artifacts / 'CAPTURE_COMPLETE').read_text().strip() != digest(artifacts / 'manifest.json'):
        fail('INCOMPLETE_CORRUPT_MANIFEST')
    major = int(manifest['postgresMajor'])
    for tool in ('initdb', 'pg_ctl', 'psql', 'pg_restore', 'pg_dump'):
        version = command([tool, '--version'], deadline).stdout.split()[-1]
        if int(version.split('.')[0]) != major:
            fail('INCOMPLETE_VERSION_RESTORE')
    for entry in manifest['artifacts']:
        path = safe_child(artifacts, entry['path'])
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        mirror.get('runs/' + run_id + '/' + entry['path'], path)
    verify_artifacts(manifest, artifacts)
    role_expected = json.loads((artifacts / 'roles.proof.json').read_text())
    if any(any(ord(c)<32 or ord(c)==127 for c in r['rolname']) for r in role_expected['roles']):
        fail('INCOMPLETE_RESTORE_ROLE_NAME_FORMAT')
    bootstrap_role=role_expected['bootstrapRole']
    role_names={r['rolname'] for r in role_expected['roles']}
    if bootstrap_role not in role_names:
        fail('INCOMPLETE_RESTORE_ROLE_SECURITY')
    password = secrets.token_urlsafe(32)
    pwfile = destination / 'initdb-password'
    pwfile.write_text(password, encoding='ascii'); pwfile.chmod(0o600)
    data = destination / 'cluster'
    target_role = 'hrms_isolated_' + secrets.token_hex(8)
    while target_role in role_names:
        target_role = 'hrms_isolated_' + secrets.token_hex(8)
    # Refuse a mixed-locale set rather than quietly creating different locale databases.
    proofs = [json.loads((artifacts / x['proof']).read_text()) for x in manifest['databaseProofs']]
    validate_restore_checks(config, proofs)
    locales = {(p['database']['collate'],p['database']['ctype'],p['database']['localeProvider']) for p in proofs}
    if len(locales) != 1 or next(iter(locales))[2] != 'c':
        fail('INCOMPLETE_LOCALE_UNSUPPORTED')
    locale_collate, locale_ctype, _ = next(iter(locales))
    # Membership GRANTs by superusers are attributed to initdb's OID-10 role.
    # Keep that source identity; a separately created operator retains access
    # while all source roles (including bootstrap) are converted to NOLOGIN.
    command(['initdb', '-D', data, '-U', bootstrap_role, '--auth=scram-sha-256', '--pwfile=' + str(pwfile),
             '--encoding=UTF8', '--no-sync', '--lc-collate=' + locale_collate, '--lc-ctype=' + locale_ctype], deadline)
    port = free_port()
    passfile = destination / 'pgpass'
    passfile.write_text('127.0.0.1:' + str(port) + ':*:*:' + password + '\n', encoding='ascii')
    passfile.chmod(0o600)
    pwfile.unlink()
    connection = {'host': '127.0.0.1', 'port': port, 'user': target_role, 'passFile': str(passfile), 'sslMode': 'disable'}
    env = pg_env(connection)
    started = False
    try:
        # No permanent process, no application endpoints, no preload/CDC workers or subscriptions.
        command(['pg_ctl', '-D', data, '-l', destination / 'postgres.log', '-w', 'start', '-o',
                 '-h 127.0.0.1 -p ' + str(port) + " -c max_connections=12 -c max_worker_processes=0 -c max_logical_replication_workers=0 -c shared_preload_libraries= -c unix_socket_directories= -c ssl=off"], deadline)
        started = True
        with Session('postgres', {**env,'PGUSER':bootstrap_role}, deadline) as session:
            target_identity = session.execute('SELECT system_identifier::text FROM pg_control_system()')[0]
            if target_identity == str(config['systemIdentifier']):
                fail('INCOMPLETE_TARGET_IDENTITY')
            session.execute('CREATE ROLE '+ident(target_role)+' LOGIN SUPERUSER PASSWORD '+literal(password))
        passfile.write_text('127.0.0.1:' + str(port) + ':*:' + target_role + ':' + password + '\n', encoding='ascii')
        # Role DDL contains no passwords; SQL was captured from pg_dumpall, never configurable callbacks.
        role_ddl=destination/'role-ddl.sql'
        role_ddl.write_text(role_ddl_without_memberships((artifacts/'roles.sql').read_text(encoding='utf-8'),bootstrap_role),encoding='utf-8')
        role_ddl.chmod(0o600)
        command(['psql', '-X', '-w', '-v', 'ON_ERROR_STOP=1', '-d', 'postgres', '-f', role_ddl], deadline, env)
        with Session('postgres',env,deadline) as session:
            replay_memberships(session,role_expected)
        with Session('postgres', env, deadline) as session:
            source_roles = session.json("SELECT json_agg(rolname ORDER BY rolname) FROM pg_roles WHERE rolname !~ '^pg_' AND rolname<>" + literal(target_role))
            for role in source_roles:
                session.execute('ALTER ROLE ' + ident(role) + ' NOLOGIN PASSWORD NULL')
        with Session('postgres', env, deadline) as session:
            role_actual = session.json(ROLE_SECURITY)
            role_actual['roles'] = [r for r in role_actual['roles'] if r['rolname'] != target_role]
            if canonical(role_actual) != canonical(role_expected):
                write_json(destination / 'role-mismatch.json', role_actual)
                fail('INCOMPLETE_RESTORE_ROLE_SECURITY')
        coverage = []
        for descriptor, proof in zip(manifest['databaseProofs'], proofs):
            meta = proof['database']; name = meta['name']
            check_database_name(name)
            if name != descriptor['name'] or name in ('postgres', 'template0', 'template1'):
                fail('INCOMPLETE_TARGET_DATABASE')
            with Session('postgres', env, deadline) as session:
                session.execute('CREATE DATABASE ' + ident(name) + ' OWNER ' + ident(meta['owner']) + ' TEMPLATE template0 ENCODING ' + literal(meta['encoding']) + ' LC_COLLATE ' + literal(meta['collate']) + ' LC_CTYPE ' + literal(meta['ctype']))
            command(['pg_restore', '-w', '-d', name, '--exit-on-error', '--no-tablespaces', '--no-subscriptions',
                     artifacts / descriptor['archive']], deadline, env)
            with Session(name, env, deadline) as session:
                # Custom archive without --create omits database ACL/settings. Restore explicitly.
                session.execute('ALTER DATABASE ' + ident(name) + ' CONNECTION LIMIT ' + str(meta['connectionLimit']))
                # Parse ACLs using PostgreSQL aclexplode, never hand-parse role-name syntax.
                if meta['acl']:
                    session.execute('REVOKE ALL ON DATABASE ' + ident(name) + ' FROM PUBLIC')
                    grants = session.json("SELECT json_agg(x) FROM (SELECT CASE WHEN grantee=0 THEN 'PUBLIC' ELSE pg_get_userbyid(grantee) END AS role,privilege_type,is_grantable FROM aclexplode(" + literal(meta['acl']) + '::aclitem[])) x')
                    for grant in grants:
                        role = 'PUBLIC' if grant['role']=='PUBLIC' else ident(grant['role'])
                        session.execute('GRANT ' + grant['privilege_type'] + ' ON DATABASE ' + ident(name) + ' TO ' + role + (' WITH GRANT OPTION' if grant['is_grantable'] else ''))
                for setting in meta['settings']:
                    for value in setting['settings']:
                        key, val = value.split('=',1)
                        if setting['role']:
                            sql = 'ALTER ROLE ' + ident(setting['role']) + ' IN DATABASE ' + ident(name)
                        else:
                            sql = 'ALTER DATABASE ' + ident(name)
                        session.execute(sql + ' SET ' + ident(key) + ' TO ' + literal(val))
            with Session(name, env, deadline) as session:
                session.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
                restored = fingerprint(session)
                restored['schemaSha256'] = schema_fingerprint(name, env, deadline)
            if canonical(restored) != canonical(proof):
                # Protected mismatch evidence, no rows in public logs.
                write_json(destination / ('mismatch-' + hashlib.sha256(name.encode()).hexdigest()[:12] + '.json'), restored)
                fail('INCOMPLETE_RESTORE_FINGERPRINT')
            coverage.append({'name': name, 'rowsSequencesObjectsAclDefaultGrants': 'VERIFIED'})
        smoke = smoke_checks(config, connection, deadline)
        for reference in manifest['files']['references']:
            if digest(safe_child(artifacts, reference['artifact'])) != reference['sha256']:
                fail('INCOMPLETE_RESTORE_FILE_HASH')
        receipt = {'kind': 'hrms_restore_receipt', 'version': 1, 'status': 'RESTORE_VERIFIED',
                   'runId': run_id, 'createdAtUtc': utcnow(), 'manifestSha256': digest(artifacts / 'manifest.json'),
                   'databases': coverage, 'security': {'status': 'VERIFIED', 'productionPasswords': 'NOT_RESTORED', 'checks': smoke},
                   'files': {'status': 'VERIFIED', 'referenceCount': len(manifest['files']['references'])},
                   'consistency': 'NOT_ATOMIC_ACROSS_DATABASES', 'targetSystemIdentifier': target_identity,
                   'elapsedSeconds': round(time.monotonic()-start,3),
                   'scope': 'POSTGRESQL_AND_REFERENCED_FILES_ONLY'}
        write_json(destination / 'restore-receipt.json', receipt)
    finally:
        if started:
            # Always stop our new cluster, even if restore/checks fail. Never touch source/existing PGDATA.
            command(['pg_ctl', '-D', data, '-w', '-m', 'fast', 'stop'], time.monotonic()+30)
    mirror.put(destination / 'restore-receipt.json', 'receipts/' + run_id + '-' + secrets.token_hex(8) + '.json')
    # Receipt remains immutable; retention discovers receipts, without a mutable pointer race.
    return receipt







