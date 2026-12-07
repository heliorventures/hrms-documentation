"""PostgreSQL CLI adapter: one snapshot keeper plus one serial dump connection."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time
import uuid
from fleet_backup import BackupError, artifact, canonical, check_database_name, command, fail, write_json


def ident(value):
    return '"' + value.replace('"', '""') + '"'


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def decode_json_rows(rows):
    # json_agg(record) may place physical newlines inside its one JSON result.
    # Parse the complete marker-delimited payload, while rejecting multiple values.
    try:
        return json.loads('\n'.join(rows))
    except (ValueError, TypeError):
        fail('INCOMPLETE_SQL_SHAPE')


def sqlstate_from_stderr(value):
    match = re.search(r'\b(?:ERROR|FATAL):\s+([0-9A-Z]{5})\b', value)
    return match.group(1) if match else None


class SqlError(BackupError):
    def __init__(self, sqlstate):
        self.sqlstate = sqlstate
        super().__init__('INCOMPLETE_SQL_' + sqlstate if sqlstate else 'INCOMPLETE_SQL')


def pg_env(connection):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith('PG')}
    env.update(PGHOST=connection['host'], PGPORT=str(connection['port']), PGUSER=connection['user'],
               PGPASSFILE=connection['passFile'], PGSSLMODE=connection['sslMode'],
               PGCLIENTENCODING='UTF8', PGCONNECT_TIMEOUT='10', PGAPPNAME='hrms-fleet-backup',
               PGOPTIONS='-c statement_timeout=120000 -c lock_timeout=5000 -c timezone=UTC -c datestyle=ISO,YMD -c extra_float_digits=3')
    for key, name in [('sslRootCert', 'PGSSLROOTCERT'), ('sslCert', 'PGSSLCERT'), ('sslKey', 'PGSSLKEY')]:
        if key in connection:
            env[name] = connection[key]
    return env


class Session:
    def __init__(self, database, env, deadline):
        check_database_name(database)
        self.deadline = deadline
        self.lines = queue.Queue(maxsize=256)
        self.errors = tempfile.TemporaryFile()
        self.process = subprocess.Popen(['psql', '-X', '-q', '-A', '-t', '-w', '-v', 'ON_ERROR_STOP=1', '-v', 'VERBOSITY=sqlstate', '-d', database],
                                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self.errors,
                                        text=True, encoding='utf-8', env=env, bufsize=1)
        def reader():
            for line in self.process.stdout:
                self.lines.put(line.rstrip('\r\n'))
            self.lines.put(None)
        self.reader = threading.Thread(target=reader, daemon=True)
        self.reader.start()
    def rows(self, sql):
        marker = 'hrms_end_' + uuid.uuid4().hex
        try:
            self.process.stdin.write(sql + ';\n\\echo ' + marker + '\n')
            self.process.stdin.flush()
        except (BrokenPipeError, OSError):
            fail('INCOMPLETE_SQL')
        while True:
            remaining = self.deadline - time.monotonic()
            if remaining <= 0:
                fail('INCOMPLETE_DEADLINE')
            try:
                row = self.lines.get(timeout=remaining)
            except queue.Empty:
                fail('INCOMPLETE_SQL_DEADLINE')
            if row is None:
                self.process.wait(timeout=5)
                self.errors.seek(0)
                raise SqlError(sqlstate_from_stderr(self.errors.read(4096).decode('utf-8', errors='replace')))
            if row == marker:
                return
            if row:
                yield row
    def execute(self, sql):
        return list(self.rows(sql))
    def json(self, sql):
        return decode_json_rows(self.execute(sql))
    def __enter__(self):
        return self
    def __exit__(self, *args):
        self.process.kill()
        self.process.wait(timeout=10)
        self.process.stdin.close()
        self.process.stdout.close()
        self.errors.close()


# Canonical source-owned query. No configurable executable SQL/callback.
REGISTRY = """SELECT coalesce(json_agg(r ORDER BY r.tenant_id,r.schema_name), '[]'::json) FROM
(SELECT tenant_id::text, db_type, db_host, db_name, schema_name, is_active,
updated_at::text FROM kabipay_ops.tenant_database) r"""

USER_SCHEMAS = "n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'"

SECURITY = """SELECT json_build_object(
'schemas', (SELECT coalesce(json_agg(x ORDER BY x.name),'[]') FROM
 (SELECT n.nspname AS name, pg_get_userbyid(n.nspowner) AS owner, n.nspacl::text AS acl
 FROM pg_namespace n WHERE """ + USER_SCHEMAS + """) x),
'relations', (SELECT coalesce(json_agg(x ORDER BY x.schema,x.name),'[]') FROM
 (SELECT n.nspname AS schema,c.relname AS name,c.relkind,pg_get_userbyid(c.relowner) AS owner,
 c.relacl::text AS acl,c.relrowsecurity,c.relforcerowsecurity
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE """ + USER_SCHEMAS + """) x),
'columns', (SELECT coalesce(json_agg(x ORDER BY x.schema,x.table_name,x.attnum),'[]') FROM
 (SELECT n.nspname AS schema,c.relname AS table_name,a.attnum,a.attname,
 format_type(a.atttypid,a.atttypmod) AS type,a.attnotnull,a.attidentity,a.attgenerated,a.attacl::text AS acl,
 pg_get_expr(d.adbin,d.adrelid) AS expression
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_attribute a ON a.attrelid=c.oid
 LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
 WHERE a.attnum>0 AND NOT a.attisdropped AND """ + USER_SCHEMAS + """) x),
'defaultGrants', (SELECT coalesce(json_agg(x ORDER BY x.owner,x.schema,x.type),'[]') FROM
 (SELECT pg_get_userbyid(d.defaclrole) AS owner,coalesce(n.nspname,'') AS schema,
 d.defaclobjtype AS type,d.defaclacl::text AS acl FROM pg_default_acl d
 LEFT JOIN pg_namespace n ON n.oid=d.defaclnamespace) x),
'policies', (SELECT coalesce(json_agg(x ORDER BY x.schemaname,x.tablename,x.policyname),'[]') FROM pg_policies x),
'functions', (SELECT coalesce(json_agg(x ORDER BY x.schema,x.name,x.args),'[]') FROM
 (SELECT n.nspname AS schema,p.proname AS name,pg_get_function_identity_arguments(p.oid) AS args,
 pg_get_userbyid(p.proowner) AS owner,p.proacl::text AS acl,pg_get_functiondef(p.oid) AS definition
 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE p.prokind IN ('f','p') AND """ + USER_SCHEMAS + """) x),
'constraints', (SELECT coalesce(json_agg(x ORDER BY x.schema,x.table_name,x.name),'[]') FROM
 (SELECT n.nspname AS schema,c.relname AS table_name,k.conname AS name,pg_get_constraintdef(k.oid) AS definition
 FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid JOIN pg_namespace n ON n.oid=c.relnamespace
 WHERE """ + USER_SCHEMAS + """) x),
'indexes', (SELECT coalesce(json_agg(x ORDER BY x.schemaname,x.indexname),'[]') FROM pg_indexes x WHERE schemaname NOT IN ('pg_catalog','information_schema')),
'views', (SELECT coalesce(json_agg(x ORDER BY x.schema,x.name),'[]') FROM
 (SELECT n.nspname AS schema,c.relname AS name,pg_get_viewdef(c.oid) AS definition
 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind IN ('v','m') AND """ + USER_SCHEMAS + """) x),
'extensions', (SELECT json_agg(x ORDER BY x.extname) FROM (SELECT extname,extversion FROM pg_extension) x))"""

ROLE_SECURITY = """SELECT json_build_object(
'bootstrapRole',pg_get_userbyid(10),
'roles',(SELECT json_agg(x ORDER BY x.rolname) FROM
 (SELECT rolname,rolsuper,rolinherit,rolcreaterole,rolcreatedb,rolreplication,rolbypassrls,rolconnlimit,rolconfig FROM pg_roles WHERE rolname !~ '^pg_') x),
'memberships',(SELECT coalesce(json_agg(x ORDER BY x.role,x.member,x.grantor),'[]') FROM
 (SELECT pg_get_userbyid(roleid) AS role,pg_get_userbyid(member) AS member,pg_get_userbyid(grantor) AS grantor,
 admin_option,inherit_option,set_option FROM pg_auth_members) x))"""

DB_METADATA = """SELECT row_to_json(x) FROM (SELECT d.datname AS name,pg_get_userbyid(d.datdba) AS owner,
pg_encoding_to_char(d.encoding) AS encoding,d.datcollate AS collate,d.datctype AS ctype,
d.datlocprovider AS "localeProvider",(coalesce(row_to_json(d)->>'datlocale',row_to_json(d)->>'daticulocale')) AS "icuLocale",d.datacl::text AS acl,
d.datconnlimit AS "connectionLimit",(SELECT spcname FROM pg_tablespace WHERE oid=d.dattablespace) AS "defaultTablespace",
(SELECT coalesce(json_agg(json_build_object('role',CASE WHEN s.setrole=0 THEN '' ELSE pg_get_userbyid(s.setrole) END,
'settings',s.setconfig) ORDER BY CASE WHEN s.setrole=0 THEN '' ELSE pg_get_userbyid(s.setrole) END),'[]') FROM pg_db_role_setting s WHERE s.setdatabase=d.oid) AS settings
FROM pg_database d WHERE d.datname=current_database()) x"""


def schema_fingerprint(database, env, deadline, snapshot=None):
    args = ['pg_dump','-w','-d',database,'--schema-only','--format=plain','--no-tablespaces','--no-subscriptions']
    if snapshot:
        args.append('--snapshot=' + snapshot)
    sql = command(args, deadline, env).stdout
    # Ignore version banners and pg_dump's randomized client-side restrict nonce.
    # SQL object definitions, COMMENT ON, ownership and grants remain covered.
    lines = [line.rstrip() for line in sql.splitlines()
             if line.strip() and not line.startswith('--') and not line.startswith('\\restrict ')
             and not line.startswith('\\unrestrict ')]
    return hashlib.sha256(('\n'.join(lines) + '\n').encode('utf-8')).hexdigest()

def parse_archive_sequence(sql, seq):
    # pg_restore's local SQL output is authoritative: sequences are not MVCC.
    statements = [line for line in sql.splitlines() if line.startswith('SELECT pg_catalog.setval(')]
    if len(statements) != 1:
        fail('INCOMPLETE_SEQUENCE_ARCHIVE')
    match = re.fullmatch(r"SELECT pg_catalog\.setval\('((?:[^']|'')*)', (-?[0-9]+), (true|false)\);", statements[0])
    if not match:
        fail('INCOMPLETE_SEQUENCE_ARCHIVE')
    qualified = match[1].replace("''", "'")
    token = r'(?:"(?:[^"]|"")+"|[a-z_][a-z0-9_$]*)'
    identity = re.fullmatch('(' + token + r')\.(' + token + ')', qualified)
    def unquote(value):
        return value[1:-1].replace('""','"') if value.startswith('"') else value
    if not identity or [unquote(identity[1]),unquote(identity[2])] != [seq['schema'],seq['name']]:
        fail('INCOMPLETE_SEQUENCE_ARCHIVE_IDENTITY')
    value = int(match[2])
    if not -(2**63) <= value < 2**63:
        fail('INCOMPLETE_SEQUENCE_ARCHIVE')
    return {'last_value':value,'is_called':match[3]=='true'}


def archive_sequence_state(archive, seq, deadline):
    # No database connection or execution: only the selected archive entry's SQL.
    # Exact identity validation also rejects any over-selection from name filters.
    sql = command(['pg_restore','--data-only','--schema='+seq['schema'],
                   '--table='+seq['name'],'--file=-',str(archive)],deadline).stdout
    return parse_archive_sequence(sql,seq)


def fingerprint(session, sequence_states=True):
    tables = session.json("SELECT coalesce(json_agg(x ORDER BY x.schema,x.name),'[]') FROM (SELECT n.nspname AS schema,c.relname AS name FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind IN ('r','p','m') AND " + USER_SCHEMAS + ') x')
    result = {'tables': [], 'sequences': [], 'security': session.json(SECURITY), 'database': session.json(DB_METADATA)}
    for table in tables:
        qualified = ident(table['schema']) + '.' + ident(table['name'])
        h = hashlib.sha256(); count = 0
        # C collation and stable PostgreSQL textual types; streamed, never aggregated in RAM.
        # A JSON-typed column can contain literal newlines. Hex framing preserves
        # exact source JSON text and gives every real row one physical wire line.
        for row in session.rows("SELECT wire FROM (SELECT encode(convert_to(row_to_json(t)::text,'UTF8'),'hex') AS wire FROM " + qualified + ' t) rows ORDER BY wire COLLATE "C"'):
            h.update(bytes.fromhex(row) + b'\n'); count += 1
        result['tables'].append({**table, 'rows': count, 'sha256': h.hexdigest()})
    sequences = session.json("SELECT coalesce(json_agg(x ORDER BY x.schema,x.name),'[]') FROM (SELECT n.nspname AS schema,c.relname AS name FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.relkind='S' AND " + USER_SCHEMAS + ') x')
    for seq in sequences:
        # Sequences have no composite row type; log_cnt is an internal WAL cache
        # counter and pg_dump/setval deliberately does not restore it.
        state = session.json('SELECT row_to_json(s) FROM (SELECT last_value,is_called FROM ' + ident(seq['schema']) + '.' + ident(seq['name']) + ') s') if sequence_states else {}
        result['sequences'].append({**seq, **state})
    return result


class Postgres:
    def __init__(self, config, deadline):
        self.config, self.deadline = config, deadline
        self.env = pg_env(config['connection'])
        self.metadata = next(x['name'] for x in config['databases'] if x['kind'] == 'metadata')
        for executable in ('psql', 'pg_dump', 'pg_dumpall', 'pg_restore'):
            output = command([executable, '--version'], deadline).stdout
            if int(output.split()[-1].split('.')[0]) != int(config['postgresMajor']):
                fail('INCOMPLETE_VERSION_CLIENT')
    def session(self, database):
        return Session(database, self.env, self.deadline)
    def boundary(self):
        with self.session(self.metadata) as session:
            identity = session.json("SELECT json_build_object('systemIdentifier',system_identifier::text,'major',current_setting('server_version_num')::int/10000) FROM pg_control_system()")
            if identity['systemIdentifier'] != str(self.config['systemIdentifier']):
                fail('INCOMPLETE_CLUSTER_IDENTITY')
            if identity['major'] != int(self.config['postgresMajor']):
                fail('INCOMPLETE_VERSION_SOURCE')
            registry = session.json(REGISTRY)
            configured = sorted((d['name'], s) for d in self.config['databases'] if d['kind']=='company' for s in d['tenantSchemas'])
            actual = sorted((r['db_name'], r['schema_name']) for r in registry)
            if actual != configured or any(r['db_type'] != 'POSTGRES' or r['db_host'] != self.config['connection']['host'] for r in registry):
                fail('INCOMPLETE_INVENTORY_REGISTRY')
            names = ','.join(literal(d['name']) for d in self.config['databases'])
            databases = session.json("SELECT coalesce(json_agg(x ORDER BY x.name),'[]') FROM (SELECT datname AS name,oid::bigint AS oid FROM pg_database WHERE datname IN (" + names + ')) x')
            if len(databases) != len(self.config['databases']):
                fail('INCOMPLETE_INVENTORY_DATABASE')
            roles = session.json(ROLE_SECURITY)
            self.company_schemas = {(r['db_name'],r['schema_name']) for r in registry}
        for db in databases:
            with self.session(db['name']) as session:
                db['schemas'] = session.json("SELECT coalesce(json_agg(nspname ORDER BY nspname),'[]') FROM pg_namespace n WHERE " + USER_SCHEMAS)
            configured_schemas = next(d['schemas'] for d in self.config['databases'] if d['name']==db['name'])
            if db['schemas'] != sorted(configured_schemas):
                fail('INCOMPLETE_INVENTORY_SCHEMA')
        return {**identity, 'registry': registry, 'databases': databases, 'roleSecurity': roles}
    def preflight(self, session, db):
        allowed = self.config.get('allowedExtensions', ['plpgsql'])
        actual = session.json('SELECT json_agg(extname ORDER BY extname) FROM pg_extension')
        if set(actual) - set(allowed) or set(allowed) - {'plpgsql', 'pgcrypto', 'uuid-ossp'}:
            fail('INCOMPLETE_UNSUPPORTED_EXTENSION')
        unsafe = session.json("SELECT json_build_object('foreign', (SELECT count(*) FROM pg_foreign_server),'subscriptions',(SELECT count(*) FROM pg_subscription),'eventTriggers',(SELECT count(*) FROM pg_event_trigger),'tablespaces',(SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.reltablespace NOT IN (0,(SELECT oid FROM pg_tablespace WHERE spcname='pg_default')) AND n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%' AND n.nspname NOT LIKE 'pg_temp%'),'databaseTablespace',(SELECT d.dattablespace<>(SELECT oid FROM pg_tablespace WHERE spcname='pg_default') FROM pg_database d WHERE d.datname=current_database()),'rlsRole', (SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname=current_user))")
        if any(unsafe[k] for k in ('foreign', 'subscriptions', 'eventTriggers', 'tablespaces', 'databaseTablespace')) or not unsafe['rlsRole']:
            fail('INCOMPLETE_UNSUPPORTED_SECURITY_DEPENDENCY')
        schemas = session.json("SELECT json_agg(nspname ORDER BY nspname) FROM pg_namespace n WHERE " + USER_SCHEMAS)
        if sorted(schemas or []) != sorted(db['schemas']):
            fail('INCOMPLETE_INVENTORY_SCHEMA')
    def capture_database(self, db, run):
        stem = 'db-' + hashlib.sha256(db['name'].encode()).hexdigest()[:16]
        dump, proof_path = run / (stem + '.dump'), run / (stem + '.proof.json')
        with self.session(db['name']) as session:
            session.execute('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
            self.preflight(session, db)
            snapshot = session.execute('SELECT pg_export_snapshot()')[0]
            captured = time.time()
            command(['pg_dump', '-w', '-d', db['name'], '--format=custom', '--snapshot=' + snapshot,
                     '--lock-wait-timeout=5000', '--no-tablespaces', '--no-subscriptions', '--file=' + str(dump)], self.deadline, self.env)
            proof = fingerprint(session,sequence_states=False)
            for seq in proof['sequences']:
                seq.update(archive_sequence_state(dump,seq,self.deadline))
            proof['schemaSha256'] = schema_fingerprint(db['name'], self.env, self.deadline, snapshot)
            refs = []
            if db['kind'] == 'company':
                for schema in db['schemas']:
                    if (db['name'], schema) not in self.company_schemas:
                        continue
                    refs.extend(session.json("SELECT coalesce(json_agg(x ORDER BY x.id),'[]') FROM (SELECT id::text,provider,bucket,storage_path AS \"relativePath\",file_size_bytes AS bytes FROM " + ident(schema) + '.file_storage) x'))
            for ref in refs:
                ref['database'] = db['name']
            session.execute('ROLLBACK')
        dump.chmod(0o600)
        write_json(proof_path, proof)
        artifacts = [artifact(dump, run, 'database'), artifact(proof_path, run, 'snapshot-proof')]
        return artifacts, {'name': db['name'], 'archive': dump.name, 'proof': proof_path.name,
                           'snapshotCapturedAtUnix': captured, 'snapshot': snapshot,
                           'sequenceStateOrigin':'ARCHIVE_SETVAL'}, refs
    def roles(self, destination):
        command(['pg_dumpall', '-w', '-l', self.metadata, '--roles-only', '--no-role-passwords', '--file=' + str(destination)], self.deadline, self.env)
        destination.chmod(0o600)







