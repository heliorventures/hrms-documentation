"""Backup safety contracts. Fixtures are synthetic and never read deployment secrets."""
import importlib.util
import json
import tempfile
import sys
import unittest
import uuid
from pathlib import Path

MODULE = Path(__file__).resolve().parents[2] / 'deploy/hrms/backup-runner/fleet_backup.py'


def backend():
    if not MODULE.exists():
        raise AssertionError('inventory-bound fleet backup implementation is missing')
    spec = importlib.util.spec_from_file_location('fleet_backup', MODULE)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class BackupSafetyTests(unittest.TestCase):
    def setUp(self):
        self.mod = backend()
        fixture_root = Path(__file__).resolve().parents[3] / 'outputs/operations-audit-20261126/backup-fixtures'
        fixture_root.mkdir(exist_ok=True)
        self.root = fixture_root / ('policy-' + uuid.uuid4().hex)
        self.root.mkdir()

    def test_missing_required_company_refuses_complete(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'INVENTORY'):
            self.mod.check_boundary([{'name': 'metadata'}, {'name': 'company_a'}], [{'name': 'metadata'}])

    def test_any_inventory_change_refuses_complete(self):
        before = [{'name': 'a', 'oid': 40, 'active': True, 'updatedAt': '1'}]
        for after in ([*before, {'name': 'b'}], [{'name': 'a', 'oid': 41, 'active': True, 'updatedAt': '1'}],
                      [{'name': 'a', 'oid': 40, 'active': False, 'updatedAt': '1'}],
                      [{'name': 'a', 'oid': 40, 'active': True, 'updatedAt': '2'}]):
            with self.subTest(after=after), self.assertRaisesRegex(self.mod.BackupError, 'INVENTORY_CHANGED'):
                self.mod.check_boundary(before, after)

    def test_manifest_detects_corruption_and_missing_artifacts(self):
        p = self.root / 'db.dump'
        p.write_bytes(b'archive')
        manifest = {'artifacts': [self.mod.artifact(p, self.root, 'database')]}
        self.mod.verify_artifacts(manifest, self.root)
        p.write_bytes(b'changed')
        with self.assertRaisesRegex(self.mod.BackupError, 'CORRUPT'):
            self.mod.verify_artifacts(manifest, self.root)
        p.unlink()
        with self.assertRaisesRegex(self.mod.BackupError, 'MISSING'):
            self.mod.verify_artifacts(manifest, self.root)

    def test_artifact_cannot_escape_run_or_use_symlink(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'PATH'):
            self.mod.safe_child(self.root, '../outside')
        with self.assertRaisesRegex(self.mod.BackupError, 'PATH'):
            self.mod.safe_child(self.root, str(self.root / 'absolute'))

    def test_missing_security_key_is_an_explicit_gap(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'SECURITY'):
            self.mod.copy_security_inputs([{'id': 'event-key', 'path': str(self.root / 'absent')}], self.root)

    def test_mutable_files_without_consistency_approval_refused(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'FILES'):
            self.mod.capture_files({'mode': 'localMutable', 'root': str(self.root)}, [], self.root)

    def test_missing_referenced_file_refused(self):
        approval = self.root / 'approval'
        approval.write_text('synthetic fixture only')
        with self.assertRaisesRegex(self.mod.BackupError, 'FILES'):
            self.mod.capture_files({'mode': 'snapshot', 'root': str(self.root), 'approvalFile': str(approval)},
                                   [{'relativePath': 'absent', 'sha256': '0'*64}], self.root)

    def test_overlapping_run_is_error(self):
        with self.mod.RunLock(self.root):
            with self.assertRaisesRegex(self.mod.BackupError, 'OVERLAP'):
                with self.mod.RunLock(self.root):
                    self.fail('overlap admitted')

    def test_restore_refuses_existing_shared_and_source_identity(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'EXISTING'):
            self.mod.check_restore_target(self.root, '1', '2')
        with self.assertRaisesRegex(self.mod.BackupError, 'IDENTITY'):
            self.mod.check_restore_target(self.root / 'new', '1', '1')

    def test_retention_failure_propagates_and_verified_set_is_preserved(self):
        class BrokenMirror:
            def run_manifests(self):
                return [{'runId': 'old', 'createdAtUtc': '2000-01-01T00:00:00Z', 'status': 'CAPTURE_COMPLETE'}]
            def latest_verified_run(self):
                return 'other'
            def delete_run(self, run_id):
                raise OSError('synthetic denied delete')
        with self.assertRaisesRegex(self.mod.BackupError, 'RETENTION'):
            self.mod.apply_retention(BrokenMirror(), 30)
        class ProtectedMirror(BrokenMirror):
            def latest_verified_run(self):
                return 'old'
            def delete_run(self, run_id):
                self.fail('last verified run must survive')
        self.mod.apply_retention(ProtectedMirror(), 30)

    def test_native_psql_multiline_json_is_one_logical_result(self):
        sys.path.insert(0, str(MODULE.parent))
        import pg_backend
        decoder = getattr(pg_backend, 'decode_json_rows', None)
        self.assertTrue(callable(decoder), 'psql JSON framing decoder is missing')
        # Actual json_agg(record) psql output contains physical newlines between records.
        self.assertEqual(decoder(['[{"db_name":"company_a"},', ' {"db_name":"company_b"}]']),
                         [{'db_name':'company_a'}, {'db_name':'company_b'}])
        with self.assertRaisesRegex(pg_backend.BackupError, 'SQL_SHAPE'):
            decoder(['{"one":1}', '{"two":2}'])

    def test_unstructured_snapshot_note_is_not_consistency_proof(self):
        approval = self.root / 'note'
        approval.write_text('a note is not approval bound to this source snapshot')
        with self.assertRaisesRegex(self.mod.BackupError, 'FILES_APPROVAL'):
            self.mod.capture_files({'mode':'snapshot','root':str(self.root),'approvalFile':str(approval)}, [], self.root)

    def test_unknown_object_store_mapping_cannot_claim_matching_files(self):
        approval = self.root / 'approval'
        approval.write_text(json.dumps({'kind':'hrms_file_snapshot_approval','version':1,'consistency':'APPROVED_MATCHING_STORAGE_SNAPSHOT','snapshotId':'synthetic','sourceSystemIdentifier':'1','root':str(self.root)}))
        content = self.root / 'same-path'
        content.write_bytes(b'wrong bucket object')
        with self.assertRaisesRegex(self.mod.BackupError, 'FILES_SOURCE_MAPPING'):
            self.mod.capture_files({'mode':'snapshot','root':str(self.root),'approvalFile':str(approval),'systemIdentifier':'1'},
                                   [{'provider':'S3','bucket':'other','relativePath':'same-path'}], self.root)

    def test_immutable_remote_refuses_duplicate_without_complete_marker(self):
        mirror_root = self.root / 'offsite-fixture'
        (mirror_root / 'runs/synthetic').mkdir(parents=True)
        mirror = self.mod.LocalMirror(mirror_root)
        local = self.root / 'source'
        local.write_bytes(b'dump')
        mirror.put(local, 'runs/synthetic/db.dump')
        with self.assertRaisesRegex(self.mod.BackupError, 'REMOTE_IMMUTABLE'):
            mirror.put(local, 'runs/synthetic/db.dump')
        self.assertFalse((mirror.root / 'runs/synthetic/CAPTURE_COMPLETE').exists())

    def test_restore_receipt_requires_exact_complete_manifest(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'CAPTURE_COMPLETE'):
            self.mod.check_restorable({'status': 'INCOMPLETE_FILES', 'kind': 'hrms_backup_manifest'})

    def test_denial_requires_permission_sqlstate_and_existing_proof_relation(self):
        sys.path.insert(0,str(MODULE.parent))
        import isolated_restore
        import pg_backend
        denial = getattr(isolated_restore,'require_permission_denial',None)
        validate = getattr(isolated_restore,'validate_restore_checks',None)
        self.assertTrue(callable(denial) and callable(validate),'strict denial verification is missing')
        denial(pg_backend.SqlError('42501'))
        for state in ('42P01','42703','08006',None):
            with self.subTest(state=state), self.assertRaisesRegex(pg_backend.BackupError,'DENIAL_SQLSTATE'):
                denial(pg_backend.SqlError(state))
        config={'verification':[{'database':'fixture_a','role':'maintenance','positiveRead':['company','allowed'],
                                 'deniedRead':['company','missing'],'deniedWrite':['company','secret']} ]}
        proofs=[{'database':{'name':'fixture_a'},'security':{'relations':[{'schema':'company','name':'allowed'}, {'schema':'company','name':'secret'}]}}]
        with self.assertRaisesRegex(pg_backend.BackupError,'RELATION_MISSING'):
            validate(config,proofs)

    def test_failed_publication_revokes_local_complete_state(self):
        manifest = {'kind':'hrms_backup_manifest','status':'CAPTURE_COMPLETE','artifacts':[]}
        self.mod.write_json(self.root/'manifest.json',manifest)
        (self.root/'CAPTURE_COMPLETE').write_text('synthetic-marker')
        manifest['status']='INCOMPLETE_REMOTE_READBACK'
        revoke = getattr(self.mod, 'revoke_local_completion', None)
        self.assertTrue(callable(revoke), 'failed publication must revoke local completion')
        revoke(self.root,manifest)
        self.assertFalse((self.root/'CAPTURE_COMPLETE').exists())
        self.assertEqual(json.loads((self.root/'manifest.json').read_text())['status'],'INCOMPLETE_REMOTE_READBACK')

    def test_database_name_cannot_override_libpq_target(self):
        passfile = self.root / 'fixture-passfile'
        passfile.write_text('synthetic-unused')
        passfile.chmod(0o600)
        config = {'version':1,'mode':'fleet','systemIdentifier':'1','postgresMajor':17,
                  'connection':{'host':'127.0.0.1','port':5432,'user':'fixture','passFile':str(passfile),'sslMode':'disable'},
                  'remote':{'kind':'local','root':str(self.root/'mirror'),'isolatedFixture':True},
                  'databases':[{'name':'metadata','kind':'metadata','schemas':['public']},
                               {'name':'company','kind':'company','schemas':['public','company'],'tenantSchemas':['company']}]}
        self.mod.check_inventory(config,self.root)
        for name in ('host=external.invalid dbname=production', 'postgresql://external.invalid/production', 'postgres://external.invalid/production'):
            config['databases'][0]['name'] = name
            with self.subTest(name=name), self.assertRaisesRegex(self.mod.BackupError, 'DATABASE_NAME'):
                self.mod.check_inventory(config,self.root)

    def test_private_inventory_rejects_unbounded_or_external_command(self):
        with self.assertRaisesRegex(self.mod.BackupError, 'CONFIG'):
            self.mod.check_inventory({'version': 1, 'callback': 'https://example.invalid'}, self.root)

    def test_archive_sequence_parser_requires_one_exact_identity(self):
        sys.path.insert(0,str(MODULE.parent))
        import pg_backend
        parse = getattr(pg_backend,'parse_archive_sequence',None)
        self.assertTrue(callable(parse),'archive-authoritative sequence parsing is missing')
        seq={'schema':'Odd schema','name':"seq'With\"Quote"}
        sql="SELECT pg_catalog.setval('\"Odd schema\".\"seq''With\"\"Quote\"', 9223372036854775807, false);"
        self.assertEqual(parse(sql,seq),{'last_value':9223372036854775807,'is_called':False})
        self.assertEqual(parse('-- native Windows output\r\n'+sql+'\r\n',seq),{'last_value':9223372036854775807,'is_called':False})
        for invalid in ('',sql+'\n'+sql,sql.replace('Odd schema','another'),sql.replace('false','NULL')):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(pg_backend.BackupError,'SEQUENCE_ARCHIVE'):
                parse(invalid,seq)

    def test_role_replay_preserves_sql_literals_and_exact_membership_options(self):
        sys.path.insert(0,str(MODULE.parent))
        import isolated_restore
        split=getattr(isolated_restore,'role_ddl_without_memberships',None)
        replay=getattr(isolated_restore,'replay_memberships',None)
        self.assertTrue(callable(split) and callable(replay),'faithful grantor replay is missing')
        ddl="-- roles\nCREATE ROLE \"grant;or\";\nCOMMENT ON ROLE \"grant;or\" IS 'literal; GRANT x TO y;';\n-- memberships\nGRANT x TO y GRANTED BY \"grant;or\";\n"
        result=split(ddl)
        self.assertIn("IS 'literal; GRANT x TO y;'",result)
        self.assertNotIn('GRANT x TO y GRANTED BY',result)
        class Recorder:
            def __init__(self): self.sql=[]
            def execute(self,sql): self.sql.append(sql)
        session=Recorder()
        proof={'bootstrapRole':'owner','roles':[{'rolname':'owner','rolsuper':True},{'rolname':'delegate','rolsuper':False}],
               'memberships':[{'role':'tenant','member':'member','grantor':'delegate','admin_option':False,'inherit_option':False,'set_option':True},
                              {'role':'tenant','member':'delegate','grantor':'owner','admin_option':True,'inherit_option':True,'set_option':True}]}
        replay(session,proof)
        self.assertIn('SET LOCAL ROLE "owner"',session.sql[0])
        self.assertIn('SET LOCAL ROLE "delegate"',session.sql[1])
        self.assertIn('ADMIN FALSE, INHERIT FALSE, SET TRUE',session.sql[1])

    def test_role_ddl_reuses_only_the_existing_bootstrap_role(self):
        sys.path.insert(0,str(MODULE.parent))
        import isolated_restore
        ddl='''-- existing initdb identity
CREATE ROLE "bootstrap;""Owner";
ALTER ROLE "bootstrap;""Owner" WITH SUPERUSER NOLOGIN;
COMMENT ON ROLE "bootstrap;""Owner" IS 'CREATE ROLE "bootstrap;""Owner";';
CREATE ROLE bootstrap_other;
GRANT bootstrap_other TO "bootstrap;""Owner";
'''
        expected='''
ALTER ROLE "bootstrap;""Owner" WITH SUPERUSER NOLOGIN;
COMMENT ON ROLE "bootstrap;""Owner" IS 'CREATE ROLE "bootstrap;""Owner";';
CREATE ROLE bootstrap_other;
'''
        self.assertEqual(isolated_restore.role_ddl_without_memberships(ddl,'bootstrap;"Owner'),expected)


if __name__ == '__main__':
    unittest.main()













