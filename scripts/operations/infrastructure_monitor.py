"""Versioned numeric monitoring with explicit missing-evidence outcomes."""
import datetime
import math
import time
from monitor_config import validate
from monitor_coverage import epoch, evaluate_organization, lsn
from monitor_state import heartbeat
from monitor_observation import connection_observation,write_observation
from monitor_inventory import compare_boundary,normalize_boundary
from monitor_attestations import private_coverage,control_coverage
from monitor_job_checks import continuity_seconds, family


def number(value): return type(value) in (int, float) and math.isfinite(value)


def evaluate(config, data, previous, now):
    limits = validate(config); inv = config['inventory']; checks = []; samples = {}
    inventory_result=compare_boundary(inv.get('boundary'),data.get('inventoryBoundary'),now,config.get('coverageIntervalSeconds',300)+60)
    checks.append(dict(id='fleet-inventory',**inventory_result))

    def add(key, status, code, **metadata):
        checks.append(dict(id=key, status=status, code=code, metadata=metadata))

    def sustained(key, active):
        before = previous.get(key, {})
        observed = data.get('jobSchedules', {}).get(family(key), {}).get('observedAt', now)
        sampled_at = min(now, observed) if number(observed) else now
        valid = number(before.get('at')) and 0 <= sampled_at-before['at'] <= continuity_seconds(config, family(key))
        since = before.get('since', sampled_at) if active and valid and before.get('active') is True else sampled_at
        if not number(since) or since > sampled_at: since = sampled_at
        samples[key] = dict(at=sampled_at, since=since, active=bool(active))
        return active and sampled_at-since >= limits['sustainedSeconds']

    pg = data.get('postgres')
    pg_observed = data.get('jobSchedules', {}).get('postgres', {}).get('observedAt', now)
    pg_sampled_at = min(now, pg_observed) if number(pg_observed) else now
    if not isinstance(pg, dict): add('postgres', 'unknown', 'PG_NOT_OBSERVED')
    elif pg.get('systemId') != inv['systemId'] or pg.get('databases') != sorted(inv['databases']):
        add('postgres', 'critical', 'PG_IDENTITY_MISMATCH')
    else:
        used = pg.get('connections'); maximum = pg.get('maxConnections'); reserved = pg.get('reservedConnections')
        if not all(number(n) for n in [used, maximum, reserved]) or maximum <= reserved:
            add('postgres', 'unknown', 'PG_CONNECTIONS_NOT_OBSERVED')
        else:
            ratio = used/(maximum-reserved)
            add('postgres', 'critical' if ratio >= .9 else 'warning' if ratio >= .8 else 'healthy',
                'PG_CONNECTION_PRESSURE' if ratio >= .8 else 'OK', connections=used,
                maxConnections=maximum, reservedConnections=reserved)
    host = data.get('host', {}); available = host.get('availableBytes'); total = host.get('totalBytes')
    if not number(available) or not number(total) or total <= 0 or not 0 <= available <= total:
        add('host-memory', 'unknown', 'HOST_MEMORY_NOT_OBSERVED')
    else:
        percent = available/total*100; low = percent < limits['hostWarningPercent']
        long = sustained('host-memory', low)
        status = 'critical' if long and percent < limits['hostCriticalPercent'] else 'warning' if low else 'healthy'
        add('host-memory', status, 'HOST_MEMORY_PRESSURE' if low else 'OK', availableBytes=available,
            totalBytes=total, availablePercent=round(percent, 2), sustained=bool(long))
    free = host.get('diskFreeBytes'); size = host.get('diskTotalBytes')
    if not number(free) or not number(size) or size <= 0 or not 0 <= free <= size:
        add('host-disk', 'unknown', 'DISK_NOT_OBSERVED')
    else:
        ratio = free/size
        add('host-disk', 'critical' if ratio < .08 else 'warning' if ratio < .15 else 'healthy',
            'DISK_PRESSURE' if ratio < .15 else 'OK', freeBytes=free, totalBytes=size)
    for expected in inv['containers']:
        key = 'container:'+expected
        rows = [row for row in data.get('containers', []) if row.get('name') == expected]
        if len(rows) != 1: add(key, 'unknown', 'CONTAINER_NOT_OBSERVED'); continue
        row = rows[0]
        if row.get('running') is not True: add(key, 'critical', 'CONTAINER_DOWN'); continue
        used = row.get('memoryBytes'); maximum = row.get('memoryLimitBytes')
        meta = {k: row.get(k) for k in ['memoryBytes', 'memoryLimitBytes', 'rssBytes', 'restartCount']}
        if not number(used) or not number(maximum) or maximum <= 0 or used < 0:
            add(key, 'unknown', 'CGROUP_MEMORY_NOT_BOUNDED', **meta); continue
        percent = used/maximum*100; high = percent > limits['containerWarningPercent']
        long = sustained(key, high); before = previous.get(key, {})
        restarted = number(before.get('restartCount')) and row.get('restartCount') != before['restartCount']
        samples[key]['restartCount'] = row.get('restartCount')
        status = 'critical' if long and percent > limits['containerCriticalPercent'] else 'warning' if high or restarted else 'healthy'
        add(key, status, 'CONTAINER_RESTARTED' if restarted else 'CGROUP_MEMORY_PRESSURE' if high else 'OK', **meta)
    for expected in inv['slots']:
        key = 'slot:'+expected['name']
        if not isinstance(pg, dict): add(key, 'unknown', 'PG_NOT_OBSERVED'); continue
        rows = [r for r in pg.get('slots', []) if r.get('name') == expected['name']]
        if len(rows) != 1: add(key, 'critical', 'REQUIRED_SLOT_MISSING'); continue
        row = rows[0]; before = previous.get(key, {})
        meta = {k: row.get(k) for k in ['retainedBytes', 'safeWalBytes', 'walStatus', 'restartLsn', 'confirmedLsn']}
        comparable = number(before.get('at')) and 0 <= pg_sampled_at-before['at'] <= continuity_seconds(config, 'postgres') and before.get('activePid') == row.get('activePid')
        feedback = comparable and row.get('replyMicros') is not None and row.get('replyMicros') != before.get('replyMicros')
        current_lsn = lsn(row.get('confirmedLsn')); prior_lsn = lsn(before.get('confirmedLsn'))
        advanced = comparable and current_lsn is not None and prior_lsn is not None and current_lsn > prior_lsn
        meta.update(feedbackChanged=bool(feedback), confirmedPositionAdvanced=bool(advanced),
                    observationAtUtc=datetime.datetime.fromtimestamp(pg_sampled_at, datetime.timezone.utc).isoformat())
        samples[key] = dict(at=pg_sampled_at, activePid=row.get('activePid'), replyMicros=row.get('replyMicros'),
                            confirmedLsn=row.get('confirmedLsn'), lastProgressAt=pg_sampled_at if feedback or advanced or not comparable else before.get('lastProgressAt', pg_sampled_at))
        if row.get('database') != expected['database'] or row.get('role') != expected['role']:
            add(key, 'critical', 'SLOT_SOURCE_MISMATCH', **meta)
        elif row.get('walStatus') in ['lost', 'unreserved'] or row.get('invalidationReason'):
            add(key, 'critical', 'SLOT_WAL_UNAVAILABLE', **meta)
        elif row.get('active') is not True: add(key, 'critical', 'SLOT_INACTIVE', **meta)
        elif comparable and current_lsn is not None and prior_lsn is not None and current_lsn < prior_lsn:
            add(key, 'critical', 'CDC_POSITION_REGRESSED', **meta)
        elif row.get('walStatus') not in ['reserved', 'extended'] or not number(row.get('retainedBytes')) or current_lsn is None:
            add(key, 'unknown', 'SLOT_WAL_NOT_OBSERVED', **meta)
        elif row.get('safeWalBytes') is None and pg.get('walLimitBytes') != -1:
            add(key, 'unknown', 'SLOT_HEADROOM_UNKNOWN', **meta)
        else:
            retained = row['retainedBytes']; safe = row.get('safeWalBytes')
            critical = retained >= limits['walCriticalBytes'] or (number(free) and free > 0 and retained >= free*.5) or (number(safe) and safe <= 0)
            warning = retained >= limits['walWarningBytes'] or (number(free) and free > 0 and retained >= free*.25)
            stalled = pg_sampled_at-samples[key]['lastProgressAt'] >= limits['sustainedSeconds']
            add(key, 'critical' if critical else 'warning' if warning or stalled else 'healthy',
                'WAL_PRESSURE' if critical or warning else 'CDC_FEEDBACK_NOT_OBSERVED' if stalled else 'OK', **meta)
    for expected in inv['connectors']:
        key = 'connector:'+expected['name']; rows = [r for r in data.get('connectors', []) if r.get('name') == expected['name']]
        if len(rows) != 1: add(key, 'unknown', 'CONNECTOR_NOT_OBSERVED'); continue
        row = rows[0]; tasks = row.get('tasks', [])
        valid = row.get('connector') == 'RUNNING' and sorted(t.get('id', -1) for t in tasks) == sorted(expected['tasks'])
        valid = valid and all(t.get('state') == 'RUNNING' for t in tasks)
        valid = valid and all(row.get(field) == expected[field] for field in ['database', 'role', 'slot'])
        if'sourceHost'in expected:valid=valid and row.get('sourceHost')==expected['sourceHost']
        if valid and'sourceHost'not in expected:add(key,'unknown','CONNECTOR_SOURCE_CLUSTER_NOT_BOUND')
        else:add(key, 'healthy' if valid else 'critical', 'OK' if valid else 'CONNECTOR_TASK_OR_SOURCE_FAILED')
    for expected in inv['groups']:
        key = 'group:'+expected['name']; rows = [r for r in data.get('groups', []) if r.get('name') == expected['name']]
        if len(rows) != 1: add(key, 'unknown', 'GROUP_NOT_OBSERVED'); continue
        row = rows[0]; parts = row.get('partitions', []); lag = 0; valid = True; offsets = []
        pairs = [(p.get('topic'), p.get('partition')) for p in parts]
        if set(pairs) != {(p['topic'], p['partition']) for p in expected['partitions']} or len(set(pairs)) != len(pairs): valid = False
        for part in parts:
            start, end, committed = (part.get(k) for k in ['start', 'end', 'committed'])
            if not all(type(n) is int for n in [start, end, committed]) or not 0 <= start <= committed <= end: valid = False; continue
            lag += end-committed
            offsets.append({k: part[k] for k in ['topic', 'partition', 'start', 'end', 'committed']})
        if type(row.get('members')) is not int or row['members'] <= 0: valid = False
        long = sustained(key, lag > 0); samples[key]['lag'] = lag
        growing = number(previous.get(key, {}).get('lag')) and lag > previous[key]['lag']
        status = 'critical' if not valid or long else 'warning' if lag else 'healthy'
        add(key, status, 'GROUP_OFFSETS_OR_MEMBERS_INVALID' if not valid else 'GROUP_LAG_PERSISTENT' if long else 'GROUP_LAG' if lag else 'OK',
            lag=lag, growing=growing, members=row.get('members'), partitions=offsets)
    for expected in inv['coverage']:
        rows = [r for r in data.get('coverage', []) if r.get('id') == expected['id']]
        result = evaluate_organization(expected, rows[0] if len(rows) == 1 else None, now, limits['coverageMaxAgeSeconds'])
        checks.append(dict(id='coverage:'+expected['id'], **result))
    proofs=[]
    for domain,private in [('controlCoverage',False),('privateCoverage',True)]:
        for expected in inv.get(domain,[]):
            key=domain+':'+expected['id'];rows=[r for r in data.get('attestations',[])if r.get('id')==key]
            groups=[g for g in data.get('groups',[])if g.get('name')==expected['group']]
            row=rows[0]if len(rows)==1 else None;group=groups[0]if len(groups)==1 else None
            proof=private_coverage(expected,row,pg,group,now,limits['coverageMaxAgeSeconds'])if private else control_coverage(expected,row,group,now,limits['coverageMaxAgeSeconds'])
            checks.append(dict(id='attestation:'+key,**proof));proofs.append(proof)
            if not private:
                # Retention/cutover proof names a historical range. There is no
                # current control-source marker protocol in these owner tables;
                # an idle Kafka group cannot fill that evidence gap.
                current=dict(status='unknown',code='CONTROL_CURRENT_SOURCE_NOT_ATTESTED',
                             metadata=dict(scope='current_control_source',boundedRangeCheck='attestation:'+key))
                checks.append(dict(id='control-current:'+expected['id'],**current));proofs.append(current)
    complete=bool(inv.get('controlCoverage'))and bool(inv.get('privateCoverage'))and all(p['status']=='healthy'for p in proofs)
    add('coverage:control-private','healthy'if complete else'unknown','OWNER_RANGES_ATTESTED'if complete else'NOT_ATTESTED')
    tracked = data.get('clickhouse', {}).get('trackedBytes')
    if not number(tracked) or tracked < 0 or 'clickhouse' not in config:
        add('clickhouse-memory', 'unknown', 'CLICKHOUSE_TRACKED_MEMORY_NOT_OBSERVED')
    else:
        maximum = config['clickhouse']['trackedLimitBytes']; percent = tracked/maximum*100
        high = percent > limits['containerWarningPercent']; long = sustained('clickhouse-memory', high)
        status = 'critical' if long and percent > limits['containerCriticalPercent'] else 'warning' if high else 'healthy'
        add('clickhouse-memory',status,'CLICKHOUSE_TRACKED_MEMORY_PRESSURE' if high else 'OK',trackedBytes=tracked,trackedLimitBytes=maximum)
    for expected in inv.get('checkpoints', []):
        key = 'checkpoint:'+expected['id']; rows = [r for r in data.get('checkpoints', []) if r.get('id') == expected['id']]
        if len(rows) != 1: add(key,'unknown','CHECKPOINT_NOT_OBSERVED'); continue
        row = rows[0]; offset = row.get('offset')
        meta = {k: row.get(k) for k in ['offset','observedAt','sourceGeneration','firstQuarantineOffset']}
        if expected['kind'] == 'control' and row.get('state') in ['QUARANTINED','PARTIAL']:
            add(key,'critical','CHECKPOINT_STICKY_FAILURE',**meta)
        elif not isinstance(offset,str) or not offset.isdecimal() or (expected['kind'] != 'control' and row.get('sourceGeneration') != str(expected['sourceGeneration'])):
            add(key,'unknown','CHECKPOINT_INVALID',**meta)
        elif expected['kind'] == 'control' and row.get('state') != 'READY': add(key,'unknown','CHECKPOINT_INVALID',**meta)
        else: add(key,'unknown','CHECKPOINT_OBSERVED_NOT_ATTESTED',**meta)
    backup = data.get('backup'); backup_valid = False
    if not isinstance(backup, dict): add('backup', 'unknown', 'BACKUP_RECEIPT_MISSING')
    else:
        created = epoch(backup.get('createdAtUtc'))
        names = [d.get('name') for d in backup.get('databases', []) if isinstance(d, dict)]
        backup_valid = (backup.get('version') == 1 and backup.get('kind') == 'hrms_backup_manifest'
            and backup.get('status') == 'CAPTURE_COMPLETE' and config.get('inventorySha256') is not None
            and backup.get('inventorySha256') == config['inventorySha256']
            and sorted(names) == sorted(inv['databases']) and created is not None
            and -5 <= now-created <= limits['backupMaxAgeSeconds'])
        files = backup.get('files', {}); security = backup.get('security', {})
        canonical = (files.get('status') in ['VERIFIED_NO_REFERENCES','APPROVED_SNAPSHOT']
            and security.get('status') == 'CAPTURED' and type(security.get('recoveryInputCount')) is int
            and security['recoveryInputCount'] > 0 and isinstance(files.get('references'),list)
            and sorted(p.get('name') for p in backup.get('databaseProofs',[]) if isinstance(p,dict)) == sorted(inv['databases']))
        backup_valid = backup_valid and canonical
        receipt_valid=backup_valid
        offsite=backup.get('remoteProof')=='OFFSITE_HASH_READBACK'and backup.get('isolatedFixture')is not True
        backup_valid=backup_valid and offsite
        inventory_bound=True
        if'boundary'in inv:
            try:inventory_bound=normalize_boundary(backup.get('inventoryBoundary'))==normalize_boundary(inv['boundary'])
            except Exception:inventory_bound=False
            backup_valid=backup_valid and inventory_bound and inventory_result['status']=='healthy'
        unknown=receipt_valid and(not offsite or'boundary'in inv and inventory_result['status']=='unknown')
        add('backup','healthy'if backup_valid else'unknown'if unknown else'critical',
            'OK'if backup_valid else'OFFSITE_BACKUP_NOT_VERIFIED'if not offsite else'LIVE_INVENTORY_NOT_OBSERVED'if unknown else'BACKUP_INCOMPLETE_OR_STALE',
            createdAtUtc=backup.get('createdAtUtc'),inventoryBoundary='live_observed'if'boundary'in inv else'configured_snapshot')
    restore = data.get('restore')
    if not isinstance(restore, dict): add('restore', 'unknown', 'RESTORE_RECEIPT_MISSING')
    else:
        created = epoch(restore.get('createdAtUtc'))
        valid = (backup_valid and restore.get('version') == 1 and restore.get('kind') == 'hrms_restore_receipt'
            and restore.get('status') == 'RESTORE_VERIFIED' and data.get('backupSha256') is not None
            and restore.get('manifestSha256') == data['backupSha256'] and created is not None
            and -5 <= now-created <= limits['restoreMaxAgeSeconds'])
        databases=restore.get('databases',[])
        valid=valid and restore.get('files',{}).get('status')=='VERIFIED' and restore.get('security',{}).get('status')=='VERIFIED'
        valid=valid and sorted(d.get('name')for d in databases if isinstance(d,dict))==sorted(inv['databases'])
        valid=valid and all(isinstance(d,dict)and d.get('rowsSequencesObjectsAclDefaultGrants')=='VERIFIED'for d in databases)
        add('restore', 'healthy' if valid else 'critical', 'OK' if valid else 'RESTORE_UNVERIFIED_OR_STALE')
    remote = data.get('externalHeartbeat')
    if not isinstance(remote, dict): add('external-heartbeat', 'unknown', 'EXTERNAL_RECEIVER_NOT_CONFIGURED')
    else:
        observed = heartbeat(remote, now, limits['heartbeatMaxAgeSeconds'])
        add('external-heartbeat', 'healthy' if observed['healthy'] else 'critical', observed['code'])
    pg_schedule = data.get('jobSchedules', {}).get('postgres', {})
    pg_observed_at = pg_schedule.get('observedAt', now)
    observation=connection_observation(pg,inv,pg_observed_at) if (
        pg_schedule.get('state', 'default') in ['default', 'observed'] and number(pg_observed_at)) else None
    add('connection-observation','healthy'if observation is not None else'unknown',
        'OK'if observation is not None else'CONNECTION_OBSERVATION_INCOMPLETE')
    from monitor_job_checks import apply_job_status
    apply_job_status(checks, samples, previous, data.get('jobSchedules', {}), now)
    status = next(s for s in ['critical', 'unknown', 'warning', 'healthy'] if any(c['status'] == s for c in checks))
    return dict(version=1, kind='hrms_runtime_monitor', runAtUtc=datetime.datetime.fromtimestamp(now, datetime.timezone.utc).isoformat(),
                status=status, expectedInventory=inv, inventorySha256=config.get('inventorySha256'), checks=checks,
                samples=samples,connectionObservation=observation,jobSchedules=data.get('jobSchedules', {}), readOnly=True, privateValuesReturned=False, alertDelivery='NOT_VERIFIED')


def run(config, *, collect=None, now=None, observation_output=None):
    from monitor_collectors import Collectors
    from monitor_state import StateStore
    from job_schedule import configuration_digest
    validate(config)
    now = time.time() if now is None else now
    store = StateStore(config.get('stateDirectory', '/var/lib/hrms-monitor'))
    # Hold one kernel lock over collection/state publication; overlapping CLI runs fail.
    with store.lock():
        previous = store.read(); samples = previous.get('samples', {})
        config_digest = configuration_digest(config)
        cached = {key.removeprefix('coverage-cache:'): value for key, value in samples.items()
                  if key.startswith('coverage-cache:')}
        cached.update({key.removeprefix('attestation-cache:'):value for key,value in samples.items()if key.startswith('attestation-cache:')})
        cached['__jobs'] = {key.removeprefix('job-cache:'): value['row'] for key,value in samples.items()
                            if key.startswith('job-cache:') and isinstance(value, dict) and isinstance(value.get('row'), dict)}
        cached['__configSha256'] = samples.get('collector-config', {}).get('sha256')
        if'inventory-boundary'in samples:cached['inventoryBoundary']=samples['inventory-boundary']
        data = (collect or Collectors(config).collect)(cached=cached, now=now)
        # Changed targets, thresholds or schedules must not inherit old alert
        # history, just as they must not reuse old collector observations.
        prior_samples = samples if cached['__configSha256'] == config_digest else {}
        result = evaluate(config, data, prior_samples, now)
        if observation_output is not None:write_observation(observation_output,result['connectionObservation'])
        next_samples = result.pop('samples')
        next_samples['collector-config'] = dict(at=now, sha256=config_digest)
        for name, row in data.get('jobCache', {}).items():
            next_samples['job-cache:'+name] = dict(at=row['at'], row=row)
        for row in data.get('coverage', []):
            if 'collectedAt' in row:
                next_samples['coverage-cache:'+row['id']] = dict(at=row['collectedAt'], row=row)
        if isinstance(data.get('inventoryBoundary'),dict):
            boundary=data['inventoryBoundary'];next_samples['inventory-boundary']=dict(at=boundary['at'],row=boundary)
        for row in data.get('attestations',[]):
            next_samples['attestation-cache:'+row['id']]=dict(at=row['collectedAt'],row=row)
        published = store.publish(result['checks'], next_samples, now, locked=True)
        result['transitions'] = published['transitions']
        return result
