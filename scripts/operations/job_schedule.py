"""Fixed monitoring families and bounded numeric five-field UTC cron policy."""
import calendar
import datetime as dt
import hashlib
import json
import math
import re

FAMILIES = {
    'postgres': ('postgres',), 'host': ('host',), 'containers': ('containers',),
    'connectors': ('connectors',), 'kafka': ('groups',),
    'clickhouse': ('clickhouse', 'checkpoints'),
    'coverage': ('inventoryBoundary', 'coverage', 'attestations'),
    'receipts': ('backup', 'backupSha256', 'restore', 'externalHeartbeat'),
}


def require(ok):
    if not ok: raise ValueError('INVALID_JOB_SCHEDULE')


def configuration_digest(config):
    return hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()


class Cron:
    def __init__(self, text):
        require(isinstance(text, str) and len(text) <= 256 and
                re.fullmatch(r'[0-9*/,\-]+(?: [0-9*/,\-]+){4}', text) is not None)
        fields = text.split(' ')
        self.values = [self.field(raw, low, high) for raw, (low, high) in
                       zip(fields, [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)])]
        self.values[4] = {n % 7 for n in self.values[4]}
        self.dom_wild = fields[2].startswith('*'); self.dow_wild = fields[4].startswith('*')
        # Leap years recur in the Gregorian 400-year cycle. With restricted
        # DOM and DOW, cron OR allows any selected weekday in a selected month.
        require((not self.dom_wild and not self.dow_wild) or
                any(day <= calendar.monthrange(2000, month)[1]
                    for month in self.values[3] for day in self.values[2]))
        self.text = text

    @staticmethod
    def field(raw, low, high):
        result = set()
        for piece in raw.split(','):
            parts = piece.split('/'); require(len(parts) <= 2 and all(parts))
            base = parts[0]; step = int(parts[1]) if len(parts) == 2 else 1
            require(1 <= step <= high-low+1)
            if base == '*': start, end = low, high
            elif '-' in base:
                ends = base.split('-'); require(len(ends) == 2 and all(n.isdigit() for n in ends))
                start, end = map(int, ends)
            else:
                require(len(parts) == 1 and base.isdigit()); start = end = int(base)
            require(low <= start <= end <= high)
            result.update(range(start, end+1, step))
        require(bool(result)); return result

    def matches(self, when):
        require(when.tzinfo is not None)
        when = when.astimezone(dt.timezone.utc)
        minute, hour, dom, month, dow = self.values
        day_matches = when.day in dom; week_matches = (when.weekday()+1) % 7 in dow
        day = day_matches and week_matches if self.dom_wild or self.dow_wild else day_matches or week_matches
        return when.minute in minute and when.hour in hour and when.month in month and day


def validate_jobs(policy):
    require(isinstance(policy, dict) and set(policy) <= set(FAMILIES))
    for row in policy.values():
        require(isinstance(row, dict) and {'enabled'} <= set(row) <=
                {'enabled', 'reconciliationCron', 'maxAgeSeconds'})
        require(type(row['enabled']) is bool)
        if 'reconciliationCron' in row: Cron(row['reconciliationCron'])
        if 'maxAgeSeconds' in row:
            require(type(row['maxAgeSeconds']) is int and 60 <= row['maxAgeSeconds'] <= 86400)


class JobSchedules:
    def __init__(self, policy, cached, now, context=None):
        validate_jobs(policy)
        require(type(now) in (int, float) and math.isfinite(now))
        self.policy = policy; self.now = now; self.slot = int(now // 60)
        self.context = configuration_digest(context)
        self.cache = {}; self.previous = cached if isinstance(cached, dict) else {}
        for name, row in policy.items():
            before = self.previous.get(name, {})
            if (isinstance(before, dict) and before.get('policy') == self.fingerprint(row)
                    and type(before.get('at')) in (int, float) and 0 <= now-before['at'] <= 86400
                    and isinstance(before.get('row'), dict) and set(before['row']) <= set(FAMILIES[name])):
                self.cache[name] = before

    def fingerprint(self, row):
        return hashlib.sha256(json.dumps([row, self.context], sort_keys=True).encode()).hexdigest()

    def due(self, name):
        row = self.policy.get(name)
        if row is None: return True
        if not row['enabled']: return False
        if 'reconciliationCron' not in row: return True
        before = self.cache.get(name, {})
        return (before.get('slot') != self.slot and
                Cron(row['reconciliationCron']).matches(dt.datetime.fromtimestamp(self.now, dt.timezone.utc)))

    def record(self, name, observation, duration_ms=0):
        if name not in self.policy: return
        self.cache[name] = dict(policy=self.fingerprint(self.policy[name]), at=self.now,
                                slot=self.slot, row=observation, durationMs=duration_ms)

    def metadata(self, name):
        rule = self.policy.get(name)
        if rule is None: return dict(state='default', observedAt=self.now)
        before = self.cache.get(name, {})
        age = self.now-before.get('at', -1e20)
        maximum = rule.get('maxAgeSeconds', 600 if name == 'coverage' else 120)
        state = ('disabled' if not rule['enabled'] else 'unobserved' if not before else
                 'expired' if age > maximum else 'observed')
        return dict(state=state, observedAt=before.get('at'), maxAgeSeconds=maximum,
                    reconciliationCron=rule.get('reconciliationCron'), durationMs=before.get('durationMs'))

    def observation(self, name):
        if self.metadata(name)['state'] != 'observed': return {}
        return self.cache[name]['row']


def inventory(config):
    validate_jobs(config.get('jobs', {}))
    return [dict(name=name, enabled=config.get('jobs', {}).get(name, {}).get('enabled', True),
                 reconciliationCron=config.get('jobs', {}).get(name, {}).get('reconciliationCron'),
                 defaultIntervalSeconds=config.get('coverageIntervalSeconds', 300) if name == 'coverage' else 60,
                 maxAgeSeconds=config.get('jobs', {}).get(name, {}).get('maxAgeSeconds', 600 if name == 'coverage' else 120),
                 commandDeadlineSeconds=config.get('timeoutSeconds', 5),
                 runDeadlineSeconds=config.get('deadlineSeconds', 35)) for name in FAMILIES]
