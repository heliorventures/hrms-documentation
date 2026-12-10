"""Scheduled absence is explicitly unmonitored, never a fabricated recovery."""


def family(check_id):
    if check_id in ('postgres', 'connection-observation') or check_id.startswith('slot:'): return 'postgres'
    if check_id.startswith('host-'): return 'host'
    if check_id.startswith('container:'): return 'containers'
    if check_id.startswith('connector:'): return 'connectors'
    if check_id.startswith('group:'): return 'kafka'
    if check_id == 'clickhouse-memory' or check_id.startswith('checkpoint:'): return 'clickhouse'
    if check_id == 'fleet-inventory' or check_id.startswith(('coverage:', 'attestation:', 'control-current:')): return 'coverage'
    if check_id in ('backup', 'restore', 'external-heartbeat'): return 'receipts'
    return None


def continuity_seconds(config, job):
    # Explicit schedules share the operator's bounded observation freshness.
    # No cron enumeration, collection or extra timer is needed to compare samples.
    rule = config.get('jobs', {}).get(job, {})
    if 'reconciliationCron' in rule:
        return rule.get('maxAgeSeconds', 600 if job == 'coverage' else 120)
    return 180


def apply_job_status(checks, samples, previous, schedules, now):
    for check in checks:
        job = family(check['id']); state = schedules.get(job, {})
        if not state: continue
        dependencies = ('postgres', 'kafka', 'clickhouse') if job == 'coverage' else ()
        missing = next((name for name in dependencies if schedules.get(name, {}).get('state', 'default')
                        not in ('default', 'observed')), None)
        if missing:
            check.update(status='unknown', code='MONITOR_DEPENDENCY_UNOBSERVED', metadata=dict(job=job, dependency=missing))
        if state['state'] not in ('default', 'observed'):
            check.update(status='unknown', code='MONITOR_JOB_'+state['state'].upper(),
                         metadata=dict(job=job, **state))
        if check['status'] == 'unknown':
            samples.pop(check['id'], None)
            continue
        # A reused observation cannot extend sustained pressure or feedback
        # progress. Keep original samples, including original timestamps.
        if state.get('observedAt') != now:
            samples.pop(check['id'], None)
            if check['id'] in previous: samples[check['id']] = previous[check['id']]
    for job, state in schedules.items():
        if state['state'] not in ('default', 'observed'):
            checks.append(dict(id='job:'+job, status='unknown',
                               code='MONITOR_JOB_'+state['state'].upper(), metadata=state))
