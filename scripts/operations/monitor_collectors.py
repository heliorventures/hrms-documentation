"""Bounded fixed read-only host, PostgreSQL, Connect and Kafka adapters.

Credentials stay in protected owner files. Raw command stderr and HTTP bodies
never become monitor result fields. Nothing here accepts an operator command.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import shutil
import ssl
import subprocess
import tempfile
import threading
import time
import urllib.request
from monitor_config import validate
from monitor_coverage import organization_sql
from monitor_state import read_protected
from monitor_process import ProcessTree
from monitor_inventory import boundary_sql
from monitor_attestation_sql import private_sql,control_sql,initial_archive_sql

DOCKER = ['docker', '--host', 'unix:///var/run/docker.sock']
MAX_BYTES = 262144


class CollectionError(RuntimeError):
    def __init__(self): super().__init__('COLLECTION_UNAVAILABLE')


class Runner:
    def __init__(self, timeout=5, deadline=35, max_bytes=MAX_BYTES):
        self.timeout = timeout; self.ends = time.monotonic()+deadline; self.max_bytes = max_bytes

    def remaining(self):
        remaining = min(self.timeout, self.ends-time.monotonic())
        if remaining <= 0: raise CollectionError()
        return remaining

    @staticmethod
    def stop(process,tree):
        # A CLI may spawn children inheriting stdout. Kill its owned tree, never
        # just the parent PID (which leaves a blocked reader and running child).
        if os.name == 'nt':
            tree.stop()
        else:
            try: os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError: pass
        if process.poll() is None: process.kill()

    def run(self, args, input=None, *, env=None):
        budget = self.remaining(); output = bytearray(); overflow = threading.Event()
        try:
            with tempfile.TemporaryFile() as source:
                if input is not None: source.write(input.encode())
                source.seek(0)
                tree = ProcessTree()
                try:
                    process = subprocess.Popen(args,stdin=source,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=env,
                        start_new_session=os.name!='nt',creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
                    tree.assign(process)
                except Exception:
                    tree.close(); raise
                thread = None
                try:
                    def consume():
                        try:
                            while True:
                                chunk = process.stdout.read1(4096)
                                if not chunk: break
                                if len(output)+len(chunk) > self.max_bytes:
                                    overflow.set(); self.stop(process,tree); break
                                output.extend(chunk)
                        except (OSError,ValueError): overflow.set()
                        finally: process.stdout.close()
                    thread = threading.Thread(target=consume, daemon=True); thread.start()
                    try: code = process.wait(timeout=budget)
                    except subprocess.TimeoutExpired:
                        self.stop(process,tree); process.wait(timeout=2); raise CollectionError() from None
                    finally: thread.join(timeout=1)
                    if code or overflow.is_set() or thread.is_alive(): raise CollectionError()
                finally:
                    # The entire owned group shares the command lifetime. A
                    # normally exited CLI may leave children even when they
                    # redirected stdout and the reader has already finished.
                    self.stop(process,tree)
                    process.wait(timeout=2)
                    tree.close()
                    if thread is not None: thread.join(timeout=1)
            return output.decode('utf-8')
        except CollectionError: raise
        except Exception: raise CollectionError() from None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_): return None


class Collectors:
    def __init__(self, config, run=None):
        self.limits = validate(config)
        self.config = config
        self.runner = Runner(config.get('timeoutSeconds', 5), config.get('deadlineSeconds', 35))
        self.run = run or self.runner.run

    def query(self, sql, database='postgres'):
        # Existing local PostgreSQL owner socket path; no secrets are exported.
        args = [*DOCKER, 'exec', '-i', self.config['postgresContainer'], 'sh', '-c',
                'exec psql -X --no-password -qAt -v ON_ERROR_STOP=1 -P pager=off -U "${POSTGRES_USER:-postgres}" -d "$1"',
                'monitor', database]
        wrapped = "BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; SET LOCAL lock_timeout='1s'; " + sql + ' COMMIT;'
        raw = self.run(args, input=wrapped).strip()
        return json.loads(raw) if raw else None

    def postgres(self):
        # pg_stat_activity aggregates only: no SQL text, addresses, PIDs or credentials.
        names = ','.join("'"+name+"'" for name in self.config['inventory']['databases'])
        sql = """SELECT jsonb_build_object(
          'systemId',(SELECT system_identifier::text FROM pg_control_system()),
          'databases',(SELECT coalesce(jsonb_agg(datname ORDER BY datname),'[]')
                       FROM pg_database WHERE datallowconn AND datname IN (""" + names + """)),
          'connections',(SELECT count(*) FROM pg_stat_activity WHERE backend_type='client backend'),
          'maxConnections',current_setting('max_connections')::bigint,
          'normalReservedConnections',coalesce(current_setting('reserved_connections',true),'0')::bigint,
          'superuserReservedConnections',current_setting('superuser_reserved_connections')::bigint,
          'maxWalSenders',current_setting('max_wal_senders')::bigint,
          'maxReplicationSlots',current_setting('max_replication_slots')::bigint,
          'reservedConnections',current_setting('superuser_reserved_connections')::bigint
              +coalesce(current_setting('reserved_connections',true),'0')::bigint,
          'clients',(SELECT coalesce(jsonb_agg(jsonb_build_object('database',datname,'role',usename,
              'connections',connections) ORDER BY datname,usename),'[]') FROM
              (SELECT datname,usename,count(*) AS connections FROM pg_stat_activity
               WHERE backend_type='client backend' GROUP BY datname,usename) aggregate_clients),
          'walLimitBytes',CASE WHEN current_setting('max_slot_wal_keep_size')='-1' THEN -1
              ELSE pg_size_bytes(current_setting('max_slot_wal_keep_size')) END,
          'slots',(SELECT coalesce(jsonb_agg(jsonb_build_object(
            'name',s.slot_name,'database',s.database,'role',r.usename,'active',s.active,
            'activePid',s.active_pid,'walStatus',s.wal_status,'safeWalBytes',s.safe_wal_size,
            'retainedBytes',pg_wal_lsn_diff(pg_current_wal_lsn(),s.restart_lsn)::bigint,
            'restartLsn',s.restart_lsn,'confirmedLsn',s.confirmed_flush_lsn,
            'replyMicros',(extract(epoch from r.reply_time)*1000000)::numeric::text,
            'invalidationReason',to_jsonb(s)->>'invalidation_reason')),'[]')
            FROM pg_replication_slots s LEFT JOIN pg_stat_replication r ON r.pid=s.active_pid));"""
        return self.query(sql)

    def host(self):
        values = {}
        with open('/proc/meminfo', encoding='ascii') as stream:
            for line in stream:
                if line.startswith(('MemAvailable:', 'MemTotal:')):
                    key, value, unit = line.split()
                    if unit != 'kB': raise CollectionError()
                    values[key[:-1]] = int(value)*1024
        usage = shutil.disk_usage(self.config.get('diskPath', '/var/lib/docker'))
        return dict(availableBytes=values['MemAvailable'], totalBytes=values['MemTotal'],
                    diskFreeBytes=usage.free, diskTotalBytes=usage.total)

    def container(self, name):
        # Format excludes Config.Env, mounts, labels, health output and logs entirely.
        raw = self.run([*DOCKER, 'inspect', '--format',
            '{"running":{{json .State.Running}},"restartCount":{{json .RestartCount}},"pid":{{json .State.Pid}}}', name])
        result = json.loads(raw); result['name'] = name; pid = result.pop('pid', None)
        if result.get('running') is not True: return result
        if type(pid) is not int or pid <= 0: raise CollectionError()
        # Read Linux host cgroup-v2 accounting independently of process RSS.
        group = None
        with open(f'/proc/{pid}/cgroup', encoding='ascii') as stream:
            for line in stream:
                if line.startswith('0::'): group = line.strip().split('::', 1)[1]
        if group is None: return result
        root = Path('/sys/fs/cgroup').resolve(); directory = (root / group.lstrip('/')).resolve()
        if not directory.is_relative_to(root): raise CollectionError()
        def numeric(filename):
            value = (directory / filename).read_text(encoding='ascii').strip()
            return 0 if value == 'max' else int(value)
        result['memoryBytes'] = numeric('memory.current'); result['memoryLimitBytes'] = numeric('memory.max')
        with open(f'/proc/{pid}/status', encoding='ascii') as stream:
            for line in stream:
                if line.startswith('VmRSS:'): result['rssBytes'] = int(line.split()[1])*1024
        return result

    def connect_get(self, host, name, suffix):
        files = self.config.get('connectTls')
        if files is None: raise CollectionError()
        for filename in files.values(): read_protected(filename)
        context = ssl.create_default_context(cafile=files['caFile'])
        context.load_cert_chain(files['certFile'], files['keyFile'])
        opener = urllib.request.build_opener(NoRedirect(), urllib.request.HTTPSHandler(context=context),
                                             urllib.request.ProxyHandler({}))
        # Hostname is the owner certificate DNS identity, never an unchecked address override.
        url = f'https://{host}:8443/connectors/{name}/{suffix}'
        ends = time.monotonic()+self.runner.remaining(); output = bytearray()
        try:
            with opener.open(urllib.request.Request(url, headers={'Accept': 'application/json'}),
                             timeout=self.runner.remaining()) as response:
                if response.status != 200: raise CollectionError()
                while True:
                    if time.monotonic() >= ends: raise CollectionError()
                    chunk = response.read1(4096)
                    if not chunk: break
                    output.extend(chunk)
                    if len(output) > MAX_BYTES: raise CollectionError()
            return json.loads(output)
        except Exception: raise CollectionError() from None

    def connector(self, expected):
        status = self.connect_get(expected['host'], expected['name'], 'status')
        source = self.connect_get(expected['host'], expected['name'], 'config')
        if status.get('name') != expected['name']: raise CollectionError()
        # Permit only these metadata fields to escape; config may contain credentials.
        return dict(name=expected['name'], connector=status.get('connector', {}).get('state'),
                    tasks=[dict(id=row.get('id'), state=row.get('state')) for row in status.get('tasks', [])],
                    database=source.get('database.dbname'), role=source.get('database.user'), slot=source.get('slot.name'),sourceHost=source.get('database.hostname'))

    def kafka(self, tool, args):
        conf = self.config.get('kafka')
        if conf is None: raise CollectionError()
        return self.run([*DOCKER, 'exec', conf['container'], 'timeout', '--signal=TERM', '--kill-after=1s', '5s', f'/opt/kafka/bin/kafka-{tool}.sh',
                         '--bootstrap-server', 'kafka:9092', '--command-config', conf['propertiesFile'], *args])

    def group(self, expected):
        describe = self.kafka('consumer-groups', ['--describe', '--group', expected['name']])
        state = self.kafka('consumer-groups', ['--describe', '--state', '--group', expected['name']])
        members = None
        for line in state.splitlines():
            cells = line.split()
            if cells and cells[0] == expected['name'] and cells[-1].isdigit(): members = int(cells[-1])
        commits = {}
        for line in describe.splitlines():
            cells = line.split()
            if len(cells) >= 6 and cells[0] == expected['name'] and cells[2].isdigit():
                key = (cells[1], int(cells[2]))
                if key in commits: raise CollectionError()
                commits[key] = int(cells[3]) if re.fullmatch('[0-9]+', cells[3]) else None
        starts = {}; ends = {}
        for topic in sorted(set(p['topic'] for p in expected['partitions'])):
            for target, timestamp in [(starts, '-2'), (ends, '-1')]:
                raw = self.kafka('get-offsets', ['--topic', topic, '--time', timestamp])
                for line in raw.splitlines():
                    match = re.fullmatch(r'([a-zA-Z0-9_.-]+):([0-9]+):([0-9]+)', line.strip())
                    if match:
                        key = (match[1], int(match[2]))
                        if key in target: raise CollectionError()
                        target[key] = int(match[3])
        # Include broker/committed partition union so removal/addition cannot look healthy.
        partitions = sorted(set(starts) | set(ends) | set(commits))
        return dict(name=expected['name'], members=members,
                    partitions=[dict(topic=t, partition=p, start=starts.get((t,p)), end=ends.get((t,p)),
                                     committed=commits.get((t,p))) for t,p in partitions])

    def clickhouse_query(self, sql):
        conf = self.config.get('clickhouse')
        if conf is None: raise CollectionError()
        return self.run([*DOCKER, 'exec', conf['container'], 'timeout', '--signal=TERM', '--kill-after=1s', '6s', 'clickhouse-client',
            '--config-file', conf['configFile'], '--readonly=2', '--max_execution_time=5',
            '--max_result_bytes=262144', '--result_overflow_mode=throw', '--query', sql])

    def clickhouse(self):
        raw = self.clickhouse_query("SELECT toInt64(value) AS trackedBytes FROM system.metrics WHERE metric='MemoryTracking' LIMIT 1 FORMAT JSONEachRow")
        return json.loads(raw)

    def checkpoint(self, expected):
        topic = expected['topic']; partition = expected['partition']
        if expected['kind'] == 'control':
            sql = f"SELECT toString(offset) AS offset,state,toString(first_quarantine_offset) AS firstQuarantineOffset,toString(observed_at) AS observedAt FROM organization.control_capture_checkpoint FINAL WHERE topic='{topic}' AND partition={partition} LIMIT 2 FORMAT JSONEachRow"
        else:
            scope = expected['scopeId']; generation = expected['sourceGeneration']; kind = expected['kind']
            sql = f"SELECT toString(kafka_offset) AS offset,toString(source_generation) AS sourceGeneration,toString(accepted_at) AS observedAt FROM private_history.{kind}_checkpoint FINAL WHERE scope_id='{scope}' AND source_generation={generation} AND topic='{topic}' AND partition_id={partition} LIMIT 2 FORMAT JSONEachRow"
        raw = self.clickhouse_query(sql); lines = [line for line in raw.splitlines() if line]
        if len(lines) != 1: raise CollectionError()
        row = json.loads(lines[0])
        # Explicit projection excludes code, record IDs, source hashes and raw rows.
        return dict(id=expected['id'], **{key: row[key] for key in ['offset', 'state', 'sourceGeneration', 'observedAt', 'firstQuarantineOffset'] if key in row})

    def attestation(self,row,private):
        proof=self.query(private_sql(row)if private else control_sql(row),row['database'])
        if not isinstance(proof,dict):raise CollectionError()
        if self.config.get('jobs', {}).get('clickhouse', {}).get('enabled') is False:
            return proof
        checkpoint=dict(id=row['id'],kind=row['purpose']if private else'control',topic=row['topic'],partition=row['partition'])
        if private:checkpoint.update(scopeId=row['tenantId'],sourceGeneration=row['sourceGeneration'])
        try:proof['checkpoint']=self.checkpoint(checkpoint)
        except Exception:pass
        if private:
            proof['initialArchives']=[]
            for archive in row['initialArchives']:
                try:
                    lines=[json.loads(line)for line in self.clickhouse_query(initial_archive_sql(row,archive)).splitlines()if line]
                    if len(lines)==1 and lines[0].get('manifestId')==archive['manifestId']:
                        proof['initialArchives'].append(dict(archive,verified=True))
                except Exception:pass
        return proof

    def collect(self, cached=None, now=None):
        from job_schedule import FAMILIES, JobSchedules, configuration_digest
        now = time.time() if now is None else now
        cached = cached or {}
        jobs = JobSchedules(self.config.get('jobs', {}), cached.get('__jobs', {}), now, context=self.config)
        selected = {name for name in FAMILIES if jobs.due(name)}
        # An explicit cron is its own collection cadence, not a second cache
        # layered over coverageIntervalSeconds. Unconfigured coverage keeps it.
        compatible = cached.get('__configSha256') == configuration_digest(self.config)
        domain_cache = cached if compatible else {}
        if ('coverage' in selected and
                'reconciliationCron' in self.config.get('jobs', {}).get('coverage', {})):
            domain_cache = {}
        result = {}; durations = {}
        for name, fields in FAMILIES.items():
            if name in selected:
                started = time.monotonic()
                fresh = self._collect(domain_cache, now, {name})
                row = {key: fresh[key] for key in fields if key in fresh}
                durations[name] = round((time.monotonic()-started)*1000, 3)
                jobs.record(name, row, durations[name])
                result.update(row)
            else:
                result.update(jobs.observation(name))
        result['jobSchedules'] = {name: jobs.metadata(name) for name in FAMILIES}
        for name, duration in durations.items(): result['jobSchedules'][name]['durationMs'] = duration
        result['jobCache'] = jobs.cache
        return result

    def _collect(self, cached, now, selected):
        now = time.time() if now is None else now
        result = {}; inv = self.config['inventory']
        def attempt(key, callback):
            try: result[key] = callback()
            except Exception: pass  # The evaluator names the exact absent expected check.
        if 'postgres' in selected: attempt('postgres', self.postgres)
        if 'host' in selected: attempt('host', self.host)
        if 'clickhouse' in selected: attempt('clickhouse', self.clickhouse)
        for field, items, collect in [('containers', inv['containers'], self.container),
                                       ('connectors', inv['connectors'], self.connector),
                                       ('groups', inv['groups'], self.group),
                                       ('checkpoints', inv.get('checkpoints', []), self.checkpoint)]:
            family = {'groups': 'kafka', 'checkpoints': 'clickhouse'}.get(field, field)
            if family not in selected: continue
            result[field] = []
            for item in items:
                try: result[field].append(collect(item))
                except Exception: pass
        result['coverage'] = []
        cached = cached or {}
        if 'coverage' in selected and 'metadataDatabase'in inv:
            prior=cached.get('inventoryBoundary',{})
            if 0<=now-prior.get('at',-1e20)<self.config.get('coverageIntervalSeconds',300):
                result['inventoryBoundary']=dict(prior['row'],at=prior['at'])
            else:
                try:result['inventoryBoundary']=dict(self.query(boundary_sql(inv['databases']),inv['metadataDatabase']),at=now)
                except Exception:pass
        for expected in inv['coverage'] if 'coverage' in selected else []:
            prior = cached.get(expected['id'], {})
            if 0 <= now-prior.get('at', -1e20) < self.config.get('coverageIntervalSeconds', 300):
                result['coverage'].append(prior['row']); continue
            try:
                row = self.query(organization_sql(expected, self.limits['coverageMaxAgeSeconds']), expected['database'])
                if row is not None: result['coverage'].append(dict(id=expected['id'], collectedAt=now, **row))
            except Exception: pass
        result['attestations']=[]
        for domain,private in [('controlCoverage',False),('privateCoverage',True)]:
            for expected in inv.get(domain,[]) if 'coverage' in selected else []:
                key=domain+':'+expected['id'];prior=cached.get(key,{})
                if 0<=now-prior.get('at',-1e20)<self.config.get('coverageIntervalSeconds',300):
                    result['attestations'].append(prior['row']);continue
                try:result['attestations'].append(dict(id=key,collectedAt=now,**self.attestation(expected,private)))
                except Exception:pass
        for key, filename in [('backup', 'backupManifestFile'), ('restore', 'restoreReceiptFile'),
                               ('externalHeartbeat', 'externalHeartbeatFile')]:
            if 'receipts' not in selected or filename not in self.config: continue
            try:
                raw = read_protected(self.config[filename]); result[key] = json.loads(raw)
                if key == 'backup': result['backupSha256'] = hashlib.sha256(raw).hexdigest()
            except Exception: pass
        return result
