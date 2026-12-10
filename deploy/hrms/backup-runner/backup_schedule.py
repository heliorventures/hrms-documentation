"""Fail-closed admission for the backup container's numeric cron schedule."""
import calendar
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo


ZONEINFO_ROOT = Path('/usr/share/zoneinfo')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def cron_field(raw, low, high):
    selected = set()
    for piece in raw.split(','):
        parts = piece.split('/')
        require(len(parts) <= 2 and all(parts), 'BACKUP_CRON has an invalid list or step')
        base = parts[0]
        step = int(parts[1]) if len(parts) == 2 else 1
        require(1 <= step <= high - low + 1, 'BACKUP_CRON step is out of range')
        if base == '*':
            start, end = low, high
        elif '-' in base:
            ends = base.split('-')
            require(len(ends) == 2 and all(n.isdigit() for n in ends), 'BACKUP_CRON has an invalid range')
            start, end = map(int, ends)
        else:
            require(len(parts) == 1 and base.isdigit(), 'BACKUP_CRON steps require a wildcard or range')
            start = end = int(base)
        require(low <= start <= end <= high, 'BACKUP_CRON field is out of range')
        selected.update(range(start, end + 1, step))
    require(bool(selected), 'BACKUP_CRON field is empty')
    return selected


def validate_cron(text):
    require(isinstance(text, str) and len(text) <= 256 and
            re.fullmatch(r'[0-9*/,\-]+(?: [0-9*/,\-]+){4}', text) is not None,
            'BACKUP_CRON must contain five numeric cron fields separated by single spaces')
    fields = text.split(' ')
    values = [cron_field(raw, low, high) for raw, (low, high) in
              zip(fields, [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)])]
    # Cron treats DOM/DOW as OR when both are restricted. A leading wildcard,
    # including */n, instead requires both fields. Every weekday occurs in every
    # month; year 2000 includes all possible Gregorian month/day combinations.
    both_restricted = not fields[2].startswith('*') and not fields[4].startswith('*')
    require(both_restricted or any(day <= calendar.monthrange(2000, month)[1]
                                  for month in values[3] for day in values[2]),
            'BACKUP_CRON cannot match a calendar date')


def validate_timezone(name, root):
    require(isinstance(name, str) and len(name) <= 128 and
            re.fullmatch(r'[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)*', name) is not None,
            'BACKUP_TIMEZONE must name an installed IANA timezone')
    try:
        root = Path(root).resolve(strict=True)
        path = (root / name).resolve(strict=True)
        require(path.is_relative_to(root) and path.is_file(), 'BACKUP_TIMEZONE must stay inside zoneinfo')
        with path.open('rb') as source:
            ZoneInfo.from_file(source, key=name)
    except (OSError, ValueError, EOFError) as exc:
        raise ValueError('BACKUP_TIMEZONE must name an installed valid IANA timezone') from exc


def validate_environment(environ, zoneinfo_root=ZONEINFO_ROOT):
    switches = {}
    for name, key in [('BACKUP_SCHEDULE_ENABLED', 'enabled'), ('BACKUP_SCHEDULE_REVIEWED', 'reviewed'),
                      ('BACKUP_RUN_ON_STARTUP', 'runOnStartup')]:
        value = environ.get(name, 'false')
        require(value in ('true', 'false'), name + ' must be exactly true or false')
        switches[key] = value == 'true'
    cron = environ.get('BACKUP_CRON', '0 2 * * *')
    timezone = environ.get('BACKUP_TIMEZONE', 'Asia/Kolkata')
    validate_cron(cron)
    validate_timezone(timezone, zoneinfo_root)
    require(not switches['enabled'] or switches['reviewed'],
            'BACKUP_SCHEDULE_REVIEWED=true is required before enabling the schedule')
    return dict(cron=cron, timezone=timezone, **switches)


def main(environ=None, zoneinfo_root=ZONEINFO_ROOT):
    try:
        validate_environment(os.environ if environ is None else environ, zoneinfo_root)
    except ValueError as exc:
        print('ERROR: ' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
