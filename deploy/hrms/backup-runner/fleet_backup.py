#!/usr/bin/env python3
"""Inventory-bound fleet capture. Protected inventories/artifacts are never public logs."""
import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid


class BackupError(RuntimeError):
    pass


def fail(code):
    raise BackupError(code)


def check_database_name(value):
    # libpq expands -d arguments containing '=' or a URI into connection options.
    if not isinstance(value, str) or not value or '=' in value or value.startswith(('postgresql://', 'postgres://')) or any(c in value for c in ('\x00', '\r', '\n')):
        fail('INCOMPLETE_DATABASE_NAME')
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()


def digest(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def private_file(path):
    path = Path(path)
    if not path.is_file() or path.is_symlink():
        fail('INCOMPLETE_CONFIG_PRIVATE_FILE')
    if os.name != 'nt' and path.stat().st_mode & 0o077:
        fail('INCOMPLETE_CONFIG_PERMISSIONS')
    return path


def safe_child(root, relative):
    root = Path(root).resolve()
    p = Path(relative)
    if p.is_absolute() or not p.parts or any(x in ('..', '.') for x in p.parts):
        fail('INCOMPLETE_PATH')
    child = root.joinpath(p)
    if child.is_symlink() or any(x.is_symlink() for x in child.parents if x != root and root in x.parents):
        fail('INCOMPLETE_PATH_SYMLINK')
    if not child.resolve().is_relative_to(root):
        fail('INCOMPLETE_PATH_ESCAPE')
    return child


def write_json(path, value):
    path = Path(path)
    temp = path.with_suffix(path.suffix + '.tmp')
    with temp.open('xb') as out:
        out.write(canonical(value))
    temp.chmod(0o600)
    os.replace(temp, path)


def revoke_local_completion(run, manifest):
    (Path(run) / 'CAPTURE_COMPLETE').unlink(missing_ok=True)
    path = Path(run) / 'manifest.json'
    if path.exists():
        write_json(path, manifest)


def artifact(path, root, kind):
    path = Path(path)
    relative = path.relative_to(root).as_posix()
    safe_child(root, relative)
    if not path.is_file():
        fail('INCOMPLETE_MISSING_ARTIFACT')
    return {'path': relative, 'kind': kind, 'sha256': digest(path), 'bytes': path.stat().st_size}


def verify_artifacts(manifest, root):
    seen = set()
    for entry in manifest['artifacts']:
        name = entry['path']
        if name in seen:
            fail('INCOMPLETE_CORRUPT_DUPLICATE')
        seen.add(name)
        path = safe_child(root, name)
        if not path.is_file():
            fail('INCOMPLETE_MISSING_ARTIFACT')
        if path.stat().st_size != entry['bytes'] or digest(path) != entry['sha256']:
            fail('INCOMPLETE_CORRUPT_ARTIFACT')


def check_boundary(before, after):
    def ordered(value):
        return sorted(value, key=lambda item: canonical(item)) if isinstance(value, list) else value
    if canonical(ordered(before)) != canonical(ordered(after)):
        fail('INCOMPLETE_INVENTORY_CHANGED')


class RunLock:
    """OS lock releases on process death; never removes another run's evidence."""
    def __init__(self, root):
        self.path = Path(root) / '.fleet-backup.lock'
    def __enter__(self):
        if self.path.is_symlink():
            fail('INCOMPLETE_PATH_SYMLINK')
        self.fd = self.path.open('a+b')
        try:
            if os.name == 'nt':
                import msvcrt
                self.fd.seek(0)
                if not self.fd.read(1):
                    self.fd.write(b'0'); self.fd.flush()
                self.fd.seek(0)
                msvcrt.locking(self.fd.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.fd.close()
            fail('INCOMPLETE_OVERLAP')
        return self
    def __exit__(self, *args):
        if os.name == 'nt':
            import msvcrt
            self.fd.seek(0)
            msvcrt.locking(self.fd.fileno(), msvcrt.LK_UNLCK, 1)
        self.fd.close()


def copy_security_inputs(inputs, run):
    if not inputs:
        fail('INCOMPLETE_SECURITY_INPUTS')
    result = []
    for item in inputs:
        if not re.fullmatch(r'[A-Za-z0-9_-]+', item['id']):
            fail('INCOMPLETE_SECURITY_IDENTIFIER')
        try:
            source = private_file(item['path'])
        except BackupError:
            fail('INCOMPLETE_SECURITY_MISSING_OR_PERMISSIONS')
        dest = safe_child(run, 'security/' + item['id'])
        dest.parent.mkdir(mode=0o700, exist_ok=True)
        with source.open('rb') as src, dest.open('xb') as out:
            shutil.copyfileobj(src, out)
        dest.chmod(0o600)
        result.append(artifact(dest, run, 'security-input'))
    return result


def capture_files(config, references, run):
    mode = config.get('mode')
    if mode == 'none' and not references:
        return [], {'status': 'VERIFIED_NO_REFERENCES', 'references': []}
    if mode != 'snapshot':
        fail('INCOMPLETE_FILES_CONSISTENCY')
    try:
        approval = private_file(config['approvalFile'])
        original_root = Path(config['root']).absolute()
        root = original_root.resolve(strict=True)
        if root != original_root:
            fail('INCOMPLETE_FILES_PATH')
        proof = json.loads(approval.read_text(encoding='utf-8-sig'))
        if (proof.get('kind') != 'hrms_file_snapshot_approval' or proof.get('version') != 1
                or proof.get('consistency') != 'APPROVED_MATCHING_STORAGE_SNAPSHOT'
                or not proof.get('snapshotId')
                or str(proof.get('sourceSystemIdentifier')) != str(config.get('systemIdentifier'))
                or not config.get('systemIdentifier')
                or Path(proof.get('root', '')).resolve() != root):
            fail('INCOMPLETE_FILES_APPROVAL')
    except (KeyError, OSError, ValueError, TypeError, BackupError):
        fail('INCOMPLETE_FILES_APPROVAL')
    entries, proven = [], []
    for reference in sorted(references, key=lambda x: canonical(x)):
        relative = reference['relativePath']
        try:
            provider = reference.get('provider', 'LOCAL')
            bucket = reference.get('bucket')
            mappings = config.get('sources', [{'provider':'LOCAL', 'bucket':None, 'root':str(root)}])
            matches = [m for m in mappings if m['provider']==provider and m.get('bucket')==bucket]
            if len(matches) != 1:
                fail('INCOMPLETE_FILES_SOURCE_MAPPING')
            mapped_root = Path(matches[0]['root']).absolute()
            if mapped_root != mapped_root.resolve(strict=True) or not mapped_root.is_relative_to(root):
                fail('INCOMPLETE_FILES_SOURCE_PATH')
            source = safe_child(mapped_root, relative)
            if not source.is_file():
                fail('INCOMPLETE_FILES_MISSING')
            if reference.get('bytes') is not None and source.stat().st_size != reference['bytes']:
                fail('INCOMPLETE_FILES_SIZE')
            expected = reference.get('sha256') or digest(source)
            if digest(source) != expected:
                fail('INCOMPLETE_FILES_HASH')
            # Flattened by digest: a referenced object can be repeated across DBs.
            dest = safe_child(run, 'files/' + expected)
            dest.parent.mkdir(mode=0o700, exist_ok=True)
            if not dest.exists():
                with source.open('rb') as src, dest.open('xb') as out:
                    shutil.copyfileobj(src, out)
                dest.chmod(0o600)
                entries.append(artifact(dest, run, 'referenced-file'))
            if digest(dest) != expected or digest(source) != expected:
                fail('INCOMPLETE_FILES_CHANGED')
            proven.append({**reference, 'sha256': expected, 'artifact': 'files/' + expected})
        except OSError:
            fail('INCOMPLETE_FILES_IO')
    return entries, {'status': 'APPROVED_SNAPSHOT', 'approvalSha256': digest(approval), 'references': proven}


def check_inventory(config, base, for_restore=False):
    allowed = {'version', 'mode', 'systemIdentifier', 'postgresMajor', 'connection', 'databases',
               'files', 'securityInputs', 'remote', 'workRoot', 'retentionDays', 'deadlineSeconds',
               'minimumFreeBytes', 'allowedExtensions', 'verification'}
    if set(config) - allowed or config.get('version') != 1 or config.get('mode') != 'fleet':
        fail('INCOMPLETE_CONFIG_FORMAT')
    try:
        dbs = config['databases']
        metadata = [x for x in dbs if x['kind'] == 'metadata']
        if len(metadata) != 1 or len(dbs) < 2 or len({x['name'] for x in dbs}) != len(dbs):
            fail('INCOMPLETE_CONFIG_DATABASES')
        for db in dbs:
            check_database_name(db['name'])
            if not db['name'] or db['name'] in ('postgres', 'template0', 'template1') or not isinstance(db['schemas'], list):
                fail('INCOMPLETE_CONFIG_DATABASES')
            if db['kind'] not in ('metadata', 'company') or not db['schemas']:
                fail('INCOMPLETE_CONFIG_DATABASES')
            if db['kind'] == 'company':
                if not db['tenantSchemas'] or not set(db['tenantSchemas']).issubset(db['schemas']):
                    fail('INCOMPLETE_CONFIG_TENANT_SCHEMAS')
        connection = config['connection']
        if set(connection) - {'host', 'port', 'user', 'passFile', 'sslMode', 'sslRootCert', 'sslCert', 'sslKey'}:
            fail('INCOMPLETE_CONFIG_CONNECTION')
        if connection['sslMode'] not in ('verify-full', 'disable'):
            fail('INCOMPLETE_CONFIG_TLS')
        if connection['sslMode'] == 'verify-full' and not connection.get('sslRootCert'):
            fail('INCOMPLETE_CONFIG_TLS_ROOT')
        if connection['sslMode'] == 'disable' and connection['host'] not in ('127.0.0.1', 'localhost', '::1'):
            fail('INCOMPLETE_CONFIG_TLS')
        if not str(config['systemIdentifier']).isdigit() or not 12 <= int(config['postgresMajor']) <= 99:
            fail('INCOMPLETE_CONFIG_CLUSTER')
        if not 10 <= int(config.get('deadlineSeconds', 3600)) <= 86400:
            fail('INCOMPLETE_CONFIG_DEADLINE')
        if not 1 <= int(config.get('retentionDays', 30)) <= 3650:
            fail('INCOMPLETE_CONFIG_RETENTION')
        if not for_restore:
            private_file(connection['passFile'])
            for key in ('sslRootCert', 'sslCert', 'sslKey'):
                if key in connection:
                    private_file(connection[key])
        remote = config['remote']
        if remote.get('kind') == 'local':
            # Only explicit isolated acceptance paths. Never implicit offsite proof.
            if remote.get('isolatedFixture') is not True:
                fail('INCOMPLETE_CONFIG_REMOTE_LOCAL')
        elif remote.get('kind') == 'rclone':
            private_file(remote['configFile'])
            if not re.fullmatch(r'[A-Za-z0-9_-]+:[A-Za-z0-9._/-]+/hrms-fleet-v1', remote['root']) or '..' in remote['root']:
                fail('INCOMPLETE_CONFIG_REMOTE_PREFIX')
        else:
            fail('INCOMPLETE_CONFIG_REMOTE')
    except (KeyError, TypeError, ValueError):
        fail('INCOMPLETE_CONFIG_REQUIRED')
    return config


def check_restore_target(path, source_identity, target_identity):
    if str(source_identity) == str(target_identity):
        fail('INCOMPLETE_TARGET_IDENTITY')
    if Path(path).exists() or Path(path).is_symlink():
        fail('INCOMPLETE_TARGET_EXISTING')


def check_restorable(manifest):
    if manifest.get('kind') != 'hrms_backup_manifest' or manifest.get('version') != 1 or manifest.get('status') != 'CAPTURE_COMPLETE':
        fail('RESTORE_REQUIRES_CAPTURE_COMPLETE')
    if manifest.get('coverage') != 'FLEET_AT_CAPTURED_BOUNDARY':
        fail('RESTORE_REQUIRES_FLEET_BOUNDARY')


class LocalMirror:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
    def put(self, local, relative):
        dest = safe_child(self.root, relative)
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if dest.exists():
            fail('INCOMPLETE_REMOTE_IMMUTABLE')
        with Path(local).open('rb') as src, dest.open('xb') as out:
            shutil.copyfileobj(src, out)
        dest.chmod(0o600)
        if digest(dest) != digest(local):
            fail('INCOMPLETE_REMOTE_READBACK')
    def get(self, relative, local):
        source = safe_child(self.root, relative)
        with source.open('rb') as src, Path(local).open('xb') as out:
            shutil.copyfileobj(src, out)
        Path(local).chmod(0o600)
    def run_manifests(self):
        return [json.loads(p.read_text()) for p in (self.root / 'runs').glob('*/manifest.json')
                if (p.parent / 'CAPTURE_COMPLETE').exists()]
    def latest_verified_run(self):
        receipts = [json.loads(p.read_text()) for p in (self.root / 'receipts').glob('*.json')]
        receipts = [r for r in receipts if r.get('status') == 'RESTORE_VERIFIED']
        if not receipts:
            return None
        receipt = max(receipts, key=lambda r:r['createdAtUtc'])
        run_id = receipt['runId']; validate_run_id(run_id)
        path = safe_child(self.root, 'runs/' + run_id)
        if digest(path / 'manifest.json') != receipt['manifestSha256']:
            fail('INCOMPLETE_RETENTION_PROTECTED_CORRUPT')
        verify_artifacts(json.loads((path / 'manifest.json').read_text()), path)
        return run_id
    def delete_run(self, run_id):
        validate_run_id(run_id)
        path = safe_child(self.root, 'runs/' + run_id)
        # Delete only manifest-owned exact immutable artifacts and our marker/manifest.
        manifest = json.loads((path / 'manifest.json').read_text())
        verify_artifacts(manifest, path)
        for entry in manifest['artifacts']:
            safe_child(path, entry['path']).unlink()
        (path / 'CAPTURE_COMPLETE').unlink()
        (path / 'manifest.json').unlink()
        for child in sorted(path.rglob('*'), key=lambda p: len(p.parts), reverse=True):
            if child.is_dir():
                child.rmdir()
        path.rmdir()


class RcloneMirror:
    def __init__(self, config, deadline):
        self.root = config['root']
        self.config = config['configFile']
        self.deadline = deadline
    def call(self, args):
        return command(['rclone', '--config', self.config, '--contimeout', '15s', '--timeout', '60s',
                        '--retries', '1', '--transfers', '1', '--checkers', '1', *args], self.deadline)
    def put(self, local, relative):
        validate_remote_path(relative)
        self.call(['copyto', str(local), self.root + '/' + relative, '--immutable'])
        # Readback is streamed to a protected unique local file, then removed.
        readback = Path(local).with_name(Path(local).name + '.readback-' + uuid.uuid4().hex)
        try:
            self.get(relative, readback)
            if digest(readback) != digest(local):
                fail('INCOMPLETE_REMOTE_READBACK')
        finally:
            readback.unlink(missing_ok=True)
    def get(self, relative, local):
        validate_remote_path(relative)
        if Path(local).exists():
            fail('INCOMPLETE_TARGET_EXISTING')
        self.call(['copyto', self.root + '/' + relative, str(local)])
        Path(local).chmod(0o600)
    def list_files(self, prefix):
        self.call(['mkdir', self.root + '/' + prefix])
        rows = json.loads(self.call(['lsjson', self.root + '/' + prefix, '--recursive', '--files-only']).stdout)
        return {row['Path'] for row in rows}
    def run_manifests(self):
        paths = self.list_files('runs')
        manifests = []
        import tempfile
        # Only directories with an explicit marker are admitted to retention.
        with tempfile.TemporaryDirectory(prefix='hrms-retention-') as tmp:
            for marker in sorted(p for p in paths if p.endswith('/CAPTURE_COMPLETE')):
                run_id = marker.split('/')[0]; validate_run_id(run_id)
                if marker != run_id + '/CAPTURE_COMPLETE' or run_id + '/manifest.json' not in paths:
                    fail('INCOMPLETE_RETENTION_LAYOUT')
                local = Path(tmp) / run_id
                self.get('runs/' + run_id + '/manifest.json', local)
                manifests.append(json.loads(local.read_text()))
        return manifests
    def latest_verified_run(self):
        import tempfile
        receipts = []
        with tempfile.TemporaryDirectory(prefix='hrms-verified-') as tmp:
            for index, name in enumerate(sorted(self.list_files('receipts'))):
                validate_remote_path(name)
                if not name.endswith('.json') or '/' in name:
                    fail('INCOMPLETE_RETENTION_RECEIPT_LAYOUT')
                local = Path(tmp) / str(index)
                self.get('receipts/' + name, local)
                receipt = json.loads(local.read_text())
                if receipt.get('kind') != 'hrms_restore_receipt' or receipt.get('status') != 'RESTORE_VERIFIED':
                    fail('INCOMPLETE_RETENTION_RECEIPT')
                receipts.append(receipt)
        if not receipts:
            return None
        receipt = max(receipts, key=lambda r:r['createdAtUtc'])
        run_id = receipt['runId']; validate_run_id(run_id)
        with tempfile.TemporaryDirectory(prefix='hrms-protected-') as tmp:
            root = Path(tmp)
            self.get('runs/' + run_id + '/manifest.json', root / 'manifest.json')
            if digest(root / 'manifest.json') != receipt['manifestSha256']:
                fail('INCOMPLETE_RETENTION_PROTECTED_CORRUPT')
            manifest = json.loads((root / 'manifest.json').read_text())
            for item in manifest['artifacts']:
                path = safe_child(root, item['path']); path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                self.get('runs/' + run_id + '/' + item['path'], path)
            verify_artifacts(manifest, root)
        return run_id
    def delete_run(self, run_id):
        validate_run_id(run_id)
        import tempfile
        prefix = self.root + '/runs/' + run_id + '/'
        with tempfile.TemporaryDirectory(prefix='hrms-expired-') as tmp:
            path = Path(tmp) / 'manifest.json'
            self.get('runs/' + run_id + '/manifest.json', path)
            manifest = json.loads(path.read_text())
            for item in manifest['artifacts']:
                validate_remote_path(item['path'])
                self.call(['deletefile', prefix + item['path']])
            self.call(['deletefile', prefix + 'CAPTURE_COMPLETE'])
            self.call(['deletefile', prefix + 'manifest.json'])
            self.call(['rmdirs', prefix, '--leave-root'])
            self.call(['rmdir', prefix])


def validate_run_id(value):
    if not re.fullmatch(r'\d{8}T\d{6}Z-[a-f0-9]{32}', value):
        fail('INCOMPLETE_PATH_RUN_ID')


def validate_remote_path(value):
    if not re.fullmatch(r'[A-Za-z0-9._/-]+', value) or '..' in value or value.startswith('/'):
        fail('INCOMPLETE_PATH_REMOTE')


def apply_retention(mirror, days):
    try:
        protected = mirror.latest_verified_run()
        if not protected:
            return {'status': 'HELD_NO_RESTORE_VERIFIED_SET', 'deleted': 0}
        cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
        deleted = 0
        for manifest in mirror.run_manifests():
            if manifest['runId'] == protected or manifest['status'] != 'CAPTURE_COMPLETE':
                continue
            created = dt.datetime.fromisoformat(manifest['createdAtUtc'].replace('Z', '+00:00'))
            if created < cutoff:
                mirror.delete_run(manifest['runId']); deleted += 1
        return {'status': 'APPLIED', 'deleted': deleted}
    except (OSError, KeyError, ValueError, BackupError) as exc:
        raise BackupError('INCOMPLETE_RETENTION') from exc


def utcnow():
    return dt.datetime.now(dt.timezone.utc).isoformat().replace('+00:00', 'Z')


def command(args, deadline, env=None, input=None):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        fail('INCOMPLETE_DEADLINE')
    # Real files avoid inherited-pipe hangs in PostgreSQL's Windows child processes.
    # The files are unnamed/private and never returned in errors or public logs.
    with tempfile.TemporaryFile() as stdout, tempfile.TemporaryFile() as stderr:
        process = None
        try:
            process = subprocess.Popen([str(x) for x in args], stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                                       stdout=stdout, stderr=stderr, env=env, text=True, encoding='utf-8',
                                       start_new_session=os.name != 'nt',
                                       creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == 'nt' else 0)
            process.communicate(input=input, timeout=remaining)
        except subprocess.TimeoutExpired as exc:
            if os.name == 'nt':
                # This PID was just created here, never supplied by an operator.
                subprocess.run(['taskkill.exe', '/PID', str(process.pid), '/T', '/F'],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10,
                               creationflags=subprocess.CREATE_NO_WINDOW, check=False)
            else:
                import signal
                os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=10)
            raise BackupError('INCOMPLETE_DEADLINE') from exc
        except OSError as exc:
            raise BackupError('INCOMPLETE_TOOL_UNAVAILABLE') from exc
        if process.returncode:
            fail('INCOMPLETE_TOOL_' + Path(str(args[0])).stem.upper())
        stdout.seek(0)
        return subprocess.CompletedProcess(args, process.returncode, stdout.read().decode('utf-8'), '')


def mirror_for(config, deadline):
    return LocalMirror(config['root']) if config['kind'] == 'local' else RcloneMirror(config, deadline)


def revalidate_boundary(before, postgres):
    try:
        after = postgres.boundary()
    except BackupError as exc:
        if any(word in str(exc) for word in ('INVENTORY', 'CLUSTER', 'SECURITY')):
            fail('INCOMPLETE_INVENTORY_CHANGED')
        raise
    check_boundary(before, after)

def capture(config_path):
    sys.path.insert(0, str(Path(__file__).parent))
    from pg_backend import Postgres
    config_path = private_file(config_path)
    config_hash = digest(config_path)
    config = check_inventory(json.loads(config_path.read_text(encoding='utf-8-sig')), config_path.parent)
    original_root = Path(config['workRoot']).absolute()
    root = original_root.resolve()
    if root != original_root:
        fail('INCOMPLETE_PATH_SYMLINK')
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink():
        fail('INCOMPLETE_PATH_SYMLINK')
    deadline = time.monotonic() + int(config.get('deadlineSeconds', 3600))
    with RunLock(root):
        run_id = dt.datetime.now(dt.timezone.utc).strftime('%Y%m%dT%H%M%SZ-') + uuid.uuid4().hex
        run = root / run_id
        run.mkdir(mode=0o700)
        manifest = {'kind': 'hrms_backup_manifest', 'version': 1, 'runId': run_id,
                    'createdAtUtc': utcnow(), 'status': 'INCOMPLETE_STARTED', 'artifacts': [],
                    'coverage': 'FLEET_AT_CAPTURED_BOUNDARY', 'consistency': 'NOT_ATOMIC_ACROSS_DATABASES',
                    'sourceSystemIdentifier': str(config['systemIdentifier']), 'postgresMajor': config['postgresMajor']}
        write_json(run / 'failure.json', manifest)
        try:
            if shutil.disk_usage(root).free < int(config.get('minimumFreeBytes', 1024**3)):
                fail('INCOMPLETE_STORAGE')
            pg = Postgres(config, deadline)
            before = pg.boundary()
            manifest['inventoryCapturedAtUtc'] = utcnow()
            manifest['inventorySha256'] = hashlib.sha256(canonical({'boundary': before, 'configurationSha256': config_hash})).hexdigest()
            manifest['databases'] = before['databases']
            manifest['inventoryBoundary'] = {key: before[key] for key in ('systemIdentifier', 'major', 'registry', 'databases')}
            references = []
            for db in sorted(config['databases'], key=lambda x: x['name']):
                artifacts, proof, refs = pg.capture_database(db, run)
                manifest['artifacts'].extend(artifacts)
                manifest.setdefault('databaseProofs', []).append(proof)
                references.extend(refs)
            roles = run / 'roles.sql'
            pg.roles(roles)
            write_json(run / 'roles.proof.json', before['roleSecurity'])
            manifest['artifacts'].append(artifact(run / 'roles.proof.json', run, 'role-security-proof'))
            manifest['artifacts'].append(artifact(roles, run, 'password-free-roles'))
            manifest['artifacts'].extend(copy_security_inputs(config['securityInputs'], run))
            files, coverage = capture_files({**config['files'], 'systemIdentifier':str(config['systemIdentifier'])}, references, run)
            manifest['artifacts'].extend(files)
            manifest['files'] = coverage
            manifest['security'] = {'status': 'CAPTURED', 'rolesPasswords': 'EXCLUDED',
                                    'recoveryInputCount': len(config['securityInputs'])}
            revalidate_boundary(before, pg)
            if digest(config_path) != config_hash:
                fail('INCOMPLETE_INVENTORY_CHANGED')
            mirror = mirror_for(config['remote'], deadline)
            for entry in manifest['artifacts']:
                mirror.put(run / entry['path'], 'runs/' + run_id + '/' + entry['path'])
            # Retention is a required step; marker remains absent on failure.
            manifest['retention'] = apply_retention(mirror, int(config.get('retentionDays', 30)))
            revalidate_boundary(before, pg)
            if digest(config_path) != config_hash:
                fail('INCOMPLETE_INVENTORY_CHANGED')
            manifest['status'] = 'CAPTURE_COMPLETE'
            manifest['remoteProof'] = 'LOCAL_ISOLATED_ADAPTER' if config['remote']['kind'] == 'local' else 'OFFSITE_HASH_READBACK'
            write_json(run / 'manifest.json', manifest)
            mirror.put(run / 'manifest.json', 'runs/' + run_id + '/manifest.json')
            marker = run / 'CAPTURE_COMPLETE'
            marker.write_text(digest(run / 'manifest.json'), encoding='ascii'); marker.chmod(0o600)
            mirror.put(marker, 'runs/' + run_id + '/CAPTURE_COMPLETE')
            (run / 'failure.json').unlink()
            return {'status': 'CAPTURE_COMPLETE', 'runId': run_id, 'manifestSha256': digest(run / 'manifest.json')}
        except Exception as exc:
            manifest['status'] = str(exc) if isinstance(exc, BackupError) else 'INCOMPLETE_INTERNAL'
            if manifest['status'] == 'CAPTURE_COMPLETE':
                manifest['status'] = 'INCOMPLETE_PUBLISH'
            revoke_local_completion(run, manifest)
            write_json(run / 'failure.json', manifest)
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest='action', required=True)
    cap = sub.add_parser('capture'); cap.add_argument('--inventory', required=True)
    res = sub.add_parser('restore'); res.add_argument('--inventory', required=True)
    res.add_argument('--run-id', required=True); res.add_argument('--destination', required=True)
    args = parser.parse_args()
    try:
        if args.action == 'capture':
            result = capture(args.inventory)
        else:
            sys.path.insert(0, str(Path(__file__).parent))
            from isolated_restore import restore
            result = restore(args.inventory, args.run_id, args.destination)
        print(json.dumps(result, sort_keys=True))
    except Exception as exc:
        print(json.dumps({'status': str(exc) if isinstance(exc, BackupError) else 'INCOMPLETE_INPUT_OR_IO'}), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())








