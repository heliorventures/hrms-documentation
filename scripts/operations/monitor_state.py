"""Protected bounded heartbeat/transition state; receiver is local unless injected."""
from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import stat
import tempfile

MAX_BYTES = 262144


def read_protected(path, max_bytes=MAX_BYTES):
    path = Path(path)
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or path.is_symlink(): raise ValueError('PROTECTED_FILE_REQUIRED')
    if os.name != 'nt' and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
        raise ValueError('PROTECTED_FILE_REQUIRED')
    with path.open('rb') as stream: raw = stream.read(max_bytes + 1)
    if len(raw) > max_bytes: raise ValueError('FILE_LIMIT_EXCEEDED')
    return raw


def heartbeat(state, now, max_age):
    completed = state.get('lastCompletedAt')
    healthy = type(completed) in (int, float) and 0 <= now - completed <= max_age
    return dict(healthy=healthy, code='OK' if healthy else 'MONITOR_RUN_MISSING',
                lastCompletedAt=completed if type(completed) in (int, float) else None)


class StateStore:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.path = self.directory / 'state.json'

    def read(self):
        if self.path.is_symlink():raise ValueError('MONITOR_STATE_INVALID')
        if not self.path.exists(): return {}
        try:
            data = json.loads(read_protected(self.path))
            if not isinstance(data, dict) or data.get('version') != 1: raise ValueError()
            return data
        except Exception: raise ValueError('MONITOR_STATE_INVALID') from None

    @contextmanager
    def lock(self):
        self.directory.mkdir(mode=0o777 if os.name == 'nt' else 0o700, parents=True, exist_ok=True)
        info = self.directory.lstat()
        if not stat.S_ISDIR(info.st_mode) or self.directory.is_symlink(): raise ValueError('STATE_DIRECTORY_INVALID')
        if os.name != 'nt' and (info.st_uid != os.geteuid() or info.st_mode & 0o077):
            raise ValueError('STATE_DIRECTORY_NOT_PRIVATE')
        lock_path = self.directory / 'state.lock'
        if lock_path.is_symlink(): raise ValueError('STATE_LOCK_INVALID')
        descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.name == 'nt':
                import msvcrt
                os.write(descriptor, b'0'); os.lseek(descriptor, 0, os.SEEK_SET)
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield
        finally: os.close(descriptor)

    def publish(self, checks, samples, now, receiver=None, *, locked=False):
        with nullcontext() if locked else self.lock():
            old = self.read(); previous = old.get('checks', {}); current = {}; events = []
            if len(checks) > 512: raise ValueError('STATE_CHECK_LIMIT')
            for check in checks:
                key = check['id']; status = check['status']; code = check['code']
                before = previous.get(key, {}); event = None
                if status != 'healthy':
                    if before.get('status') != status or before.get('code') != code: event = 'failure'
                    elif now - before.get('sentAt', 0) >= 3600: event = 'repeat'
                elif before.get('status') not in (None, 'healthy'): event = 'recovery'
                sent = before.get('sentAt', 0)
                if event:
                    receipt = dict(id=key, status=status, code=code, event=event, at=now)
                    if receiver is not None:
                        # Test/owner adapter contract: raising means delivery failed and will be retried.
                        receiver(receipt)
                    events.append(receipt); sent = now
                current[key] = dict(status=status, code=code, sentAt=sent)
            # No unbounded history: retain current inventory only, with expiring numeric samples.
            bounded_samples = {key: value for key, value in samples.items()
                               if isinstance(value, dict) and 0 <= now - value.get('at', -1e20) <= 604800}
            result = dict(version=1, lastCompletedAt=now, checks=current, samples=bounded_samples,
                          transitions=events, receiver='local' if receiver is None else 'injected')
            raw = json.dumps(result, separators=(',', ':'), allow_nan=False).encode()
            if len(raw) > MAX_BYTES: raise ValueError('STATE_SIZE_LIMIT')
            descriptor, temporary = tempfile.mkstemp(prefix='.state-', dir=self.directory)
            try:
                with os.fdopen(descriptor, 'wb') as stream:
                    stream.write(raw); stream.flush(); os.fsync(stream.fileno())
                os.replace(temporary, self.path)
            finally:
                if os.path.exists(temporary): os.unlink(temporary)
            return result
