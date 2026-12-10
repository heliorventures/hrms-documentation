"""Bounded read-only numeric PostgreSQL 16/17 statistics snapshots."""
import argparse
import json
import math
import os
from pathlib import Path
import re
import stat
import time
from monitor_collectors import DOCKER, Runner
from monitor_state import read_protected

LIMIT = 1000
MAX_BYTES = 262144
COUNTERS = ('calls', 'total_exec_time', 'total_plan_time', 'rows',
            'shared_blks_hit', 'shared_blks_read', 'shared_blks_dirtied',
            'shared_blks_written', 'local_blks_hit', 'local_blks_read',
            'local_blks_dirtied', 'local_blks_written', 'temp_blks_read',
            'temp_blks_written', 'wal_records', 'wal_fpi', 'wal_bytes')
KEYS = ('queryId', 'userId', 'dbId', 'toplevel')
ROW_KEYS = KEYS + ('statsSince',)
IDENTITY_SQL = """SELECT jsonb_build_object(
 'systemId',(SELECT system_identifier::text FROM pg_control_system()),
 'major',current_setting('server_version_num')::int/10000,
 'serverVersion',current_setting('server_version_num')::int,
 'postmaster',pg_postmaster_start_time()::text,
 'databases',(SELECT jsonb_agg(datname ORDER BY datname COLLATE "C")
 FROM pg_database WHERE datallowconn AND NOT datistemplate));"""
EXTENSION_SQL = """SELECT coalesce((SELECT jsonb_build_object('schema',n.nspname,
 'version',e.extversion) FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace
 WHERE e.extname='pg_stat_statements'),'null'::jsonb);"""


class Transport:
    def __init__(self, settings, run):
        self.settings = settings
        self.run = run or Runner(timeout=5,deadline=35,max_bytes=MAX_BYTES).run

    def query(self, sql, database='postgres'):
        args = [*DOCKER,'exec','-i',self.settings['postgresContainer'],'sh','-c',
                'exec psql -X --no-password -qAt -v ON_ERROR_STOP=1 -P pager=off '
                '-h /var/run/postgresql -U "${POSTGRES_USER:-postgres}" -d "$1"',
                'profile',database]
        wrapped = "BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; SET LOCAL lock_timeout='1s'; SET LOCAL search_path=pg_catalog; " + sql + ' COMMIT;'
        return json.loads(self.run(args,input=wrapped).strip())


def fail(code='PROFILE_INVALID'):
    raise ValueError(code)


def config(value):
    if type(value) is not dict or set(value) != {'postgresContainer','systemId','databases'}: fail()
    if not isinstance(value['postgresContainer'], str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', value['postgresContainer']): fail()
    if not isinstance(value['systemId'], str) or not re.fullmatch(r'[0-9]{1,20}', value['systemId']): fail()
    names = value['databases']
    if type(names) is not list or not 1 <= len(names) <= 16: fail()
    if any(type(n) is not str or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_-]{0,62}',n) for n in names): fail()
    if names != sorted(set(names)): fail()
    return value


def stats_sql(schema, major=17):
    if type(schema) is not str or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,62}', schema): fail('UNSUPPORTED_EXTENSION_SCHEMA')
    fields = ",".join("'%s',%s" % (key,key) for key in COUNTERS)
    since = 'stats_since::text' if major == 17 else 'NULL::text'
    return '''SELECT jsonb_build_object('reset',(SELECT stats_reset::text FROM "%s".pg_stat_statements_info),
 'dealloc',(SELECT dealloc FROM "%s".pg_stat_statements_info),
 'rows',(SELECT coalesce(jsonb_agg(r ORDER BY r->>'queryId',r->>'userId',r->>'toplevel'),'[]'::jsonb)
 FROM (SELECT jsonb_build_object('queryId',queryid::text,'userId',userid,
 'dbId',dbid,'toplevel',toplevel,'statsSince',%s,%s) AS r FROM "%s".pg_stat_statements
 WHERE dbid=(SELECT oid FROM pg_database WHERE datname=current_database())
 ORDER BY queryid,userid,toplevel LIMIT 1001) bounded));''' % (schema,schema,since,fields,schema)


def number(value):
    return type(value) in (int,float) and math.isfinite(value) and value >= 0


def validate_snapshot(value):
    if type(value) is not dict or set(value) != {'version','at','identity','databases'} or value['version'] != 1 or not number(value['at']): fail()
    identity = value['identity']
    if type(identity) is not dict or set(identity) != {'systemId','major','serverVersion','postmaster','databases'}: fail()
    config(dict(postgresContainer='validated',systemId=identity['systemId'],databases=identity['databases']))
    if type(identity['major']) is not int or identity['major'] not in (16,17): fail('UNSUPPORTED_POSTGRES_MAJOR')
    if type(identity['serverVersion']) is not int or identity['serverVersion']//10000 != identity['major']: fail()
    if type(identity['postmaster']) is not str or not 1 <= len(identity['postmaster']) <= 80: fail()
    entries = value['databases']
    if type(entries) is not list or [d.get('database') for d in entries if type(d) is dict] != identity['databases']: fail()
    for db in entries:
        if db.get('state') == 'unverified':
            if set(db) != {'database','state'}: fail()
            continue
        if set(db) != {'database','state','reset','dealloc','rows'} or db['state'] != 'verified': fail()
        if type(db['reset']) is not str or not 1 <= len(db['reset']) <= 80 or type(db['dealloc']) is not int or db['dealloc'] < 0: fail()
        if type(db['rows']) is not list or len(db['rows']) > LIMIT: fail('STATEMENT_LIMIT_EXCEEDED')
        seen = set()
        for row in db['rows']:
            if type(row) is not dict or set(row) != set(ROW_KEYS+COUNTERS): fail()
            if identity['major'] == 17:
                if type(row['statsSince']) is not str or not 1 <= len(row['statsSince']) <= 80: fail()
            elif row['statsSince'] is not None: fail()
            if type(row['queryId']) is not str or not re.fullmatch(r'-?[0-9]{1,20}',row['queryId']): fail()
            if any(type(row[k]) is not int or row[k] < 0 for k in ('userId','dbId')) or type(row['toplevel']) is not bool: fail()
            if any(not number(row[k]) for k in COUNTERS): fail()
            key = tuple(row[k] for k in KEYS)
            if key in seen: fail()
            seen.add(key)
    return value


def snapshot(settings, run=None):
    settings = config(settings)
    transport = Transport(settings,run)
    identity = transport.query(IDENTITY_SQL)
    if type(identity) is not dict or identity.get('systemId') != settings['systemId'] or identity.get('databases') != settings['databases']: fail('IDENTITY_INVENTORY_MISMATCH')
    if identity.get('major') not in (16,17): fail('UNSUPPORTED_POSTGRES_MAJOR')
    databases = []
    for database in settings['databases']:
        extension = transport.query(EXTENSION_SQL,database)
        if extension is None:
            databases.append(dict(database=database,state='unverified'))
            continue
        if type(extension) is not dict or set(extension) != {'schema','version'} or extension['version'] not in ('1.10','1.11'): fail('UNSUPPORTED_EXTENSION_VERSION')
        expected_version = '1.11' if identity['major'] == 17 else '1.10'
        if extension['version'] != expected_version: fail('UNSUPPORTED_EXTENSION_VERSION')
        data = transport.query(stats_sql(extension['schema'],identity['major']),database)
        if type(data) is not dict: fail()
        databases.append(dict(database=database,state='verified',**data))
    # A restart, database change or upgrade during collection invalidates the sample.
    if transport.query(IDENTITY_SQL) != identity: fail('IDENTITY_CHANGED')
    return validate_snapshot(dict(version=1,at=time.time(),identity=identity,databases=databases))


def compare(before, after):
    validate_snapshot(before); validate_snapshot(after)
    # PG16 lacks per-entry stats_since: selective resets can regrow counters between endpoints.
    if before['identity']['major'] == 16: fail('PG16_RESET_CONTINUITY_UNVERIFIED')
    if before['identity'] != after['identity'] or after['at'] <= before['at']: fail('CONTINUITY_UNVERIFIED')
    queries = []
    for old, new in zip(before['databases'],after['databases']):
        if old['state'] != 'verified' or new['state'] != 'verified': fail('STATISTICS_UNVERIFIED')
        if old['reset'] != new['reset'] or old['dealloc'] != new['dealloc']: fail('COUNTERS_RESET_OR_EVICTED')
        a = {tuple(r[k] for k in KEYS): r for r in old['rows']}
        b = {tuple(r[k] for k in KEYS): r for r in new['rows']}
        # New or disappearing entries cannot prove a full interval from two endpoints.
        if a.keys() != b.keys(): fail('STATEMENT_SET_CHANGED')
        for key, row in b.items():
            if row['statsSince'] != a[key]['statsSince']: fail('ENTRY_COUNTERS_RESET')
            delta = {k: row[k]-a[key][k] for k in COUNTERS}
            if any(v < 0 for v in delta.values()): fail('COUNTERS_DECREASED')
            queries.append(dict(database=new['database'],**{k:row[k] for k in KEYS},**delta))
    queries.sort(key=lambda r:r['total_exec_time'],reverse=True)
    return dict(version=1,intervalSeconds=after['at']-before['at'],
                scope='Observed stable pg_stat_statements entries; not total server workload',
                queries=queries, rankings={key:[i for i,_ in sorted(enumerate(queries),key=lambda pair:pair[1][key],reverse=True)]
                    for key in ('calls','total_exec_time','shared_blks_read','temp_blks_written','wal_bytes')})


def private_write(path, value):
    path = Path(path); parent = path.parent
    info = parent.lstat()
    if parent.is_symlink() or not stat.S_ISDIR(info.st_mode): fail('PRIVATE_DIRECTORY_REQUIRED')
    if os.name != 'nt' and (info.st_uid != os.geteuid() or info.st_mode & 0o077): fail('PRIVATE_DIRECTORY_REQUIRED')
    raw = json.dumps(value,allow_nan=False,separators=(',',':')).encode()
    if len(raw) > MAX_BYTES: fail('FILE_LIMIT_EXCEEDED')
    fd = os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    try:
        with os.fdopen(fd,'wb') as stream: stream.write(raw)
    except Exception:
        path.unlink(); raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command',required=True)
    one = commands.add_parser('snapshot'); one.add_argument('--config',required=True); one.add_argument('--output',required=True)
    two = commands.add_parser('compare'); two.add_argument('--before',required=True); two.add_argument('--after',required=True); two.add_argument('--output',required=True)
    args = parser.parse_args()
    try:
        if args.command == 'snapshot': result = snapshot(json.loads(read_protected(args.config)))
        else: result = compare(json.loads(read_protected(args.before)),json.loads(read_protected(args.after)))
        private_write(args.output,result)
    except Exception:
        # Do not print driver errors, command output, input contents or paths.
        print('PROFILE_UNAVAILABLE: verify protected inputs, supported versions, continuity and collection limits')
        return 1
    print('PROFILE_SAVED'); return 0


if __name__ == '__main__': raise SystemExit(main())
