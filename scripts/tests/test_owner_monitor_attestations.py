"""Routine monitoring consumes accepted owner evidence without producing it."""
import copy
from pathlib import Path
import sys
import unittest
OPS=Path(__file__).resolve().parents[1]/'operations';sys.path.insert(0,str(OPS))


def private_expected():
    return dict(id='audit',database='metadata',schema='tenant_fixture',tenantId='00000000-0000-4000-8000-000000000001',
        purpose='audit',sourceGeneration=2,slot='source_slot',topic='audit',partition=0,group='audit-reader',
        initialArchives=[dict(table='audit_log',manifestId='00000000-0000-4000-8000-000000000005',sha256='a'*64)])


def private_evidence():
    return dict(evidence=dict(id='00000000-0000-4000-8000-000000000006',source_marker_id='00000000-0000-4000-8000-000000000007',
        tenant_id='00000000-0000-4000-8000-000000000001',purpose='audit',producer_generation=2,through_position=0,
        source_lsn='0/10',source_frame_count=0,expected_partitions=1,covered_partitions=1,archive_sha256='b'*64,
        restore_sha256='b'*64,restore_verified_at='1970-01-01T00:15:50Z',accepted_at='1970-01-01T00:16:00Z',
        expires_at='1970-01-01T00:20:00Z',revoked_at=None,quarantined_rows=0,acceptance_sha256='c'*64),
        marker=dict(id='00000000-0000-4000-8000-000000000007',tenant_id='00000000-0000-4000-8000-000000000001',
                    producer_generation=2,through_position=0,source_lsn='0/10',created_at='1970-01-01T00:15:40Z'),
        cutover=dict(producer_generation=2,source_database='metadata',source_schema='tenant_fixture'),
        sourceWindow=dict(count=0,latestPosition=0,scopeUnknown=False),
        checkpoint=dict(offset='0',sourceGeneration='2'),
        initialArchives=[dict(table='audit_log',manifestId='00000000-0000-4000-8000-000000000005',sha256='a'*64,verified=True)])


class OwnerAttestationTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((OPS/'monitor_attestations.py').exists(),'Executable owner attestation composition is missing')
        import monitor_attestations
        self.m=monitor_attestations

    def private(self,row=None):
        return self.m.private_coverage(private_expected(),private_evidence()if row is None else row,
            dict(slots=[dict(name='source_slot',database='metadata',active=True,confirmedLsn='0/20')]),
            dict(partitions=[dict(topic='audit',partition=0,start=0,end=1,committed=1)],members=1),1000,600)

    def test_accepted_zero_row_idle_source_and_archive_can_be_attested(self):
        result=self.private()
        self.assertEqual(result['status'],'healthy')
        self.assertEqual(result['metadata']['throughPosition'],0)
        self.assertEqual(result['metadata']['markerId'],'00000000-0000-4000-8000-000000000007')

    def test_private_missing_expired_revoked_generation_partial_quarantine_and_restore_conflict_fail(self):
        self.assertEqual(self.private({})['status'],'unknown')
        for field,value in [('expires_at','1970-01-01T00:16:30Z'),('revoked_at','1970-01-01T00:16:20Z'),
            ('producer_generation',1),('covered_partitions',0),('quarantined_rows',1),('restore_sha256','d'*64),
            ('restore_verified_at','1970-01-01T00:17:00Z')]:
            row=private_evidence();row['evidence'][field]=value
            with self.subTest(field=field):self.assertEqual(self.private(row)['status'],'critical')

    def test_private_source_advance_missing_archive_or_checkpoint_cannot_attest(self):
        for field,value in [('sourceWindow',dict(count=1,latestPosition=1,scopeUnknown=False)),('initialArchives',[]),('checkpoint',dict(offset='0',sourceGeneration='1')),
                            ('checkpoint',dict(offset='2',sourceGeneration='2'))]:
            row=private_evidence();row[field]=value
            self.assertNotEqual(self.private(row)['status'],'healthy')

    def test_private_window_requires_index_and_bounded_metadata_without_envelope_hashing(self):
        from monitor_attestation_sql import private_sql
        sql=private_sql(private_expected())
        self.assertNotIn('event_envelope',sql)
        self.assertNotIn('payload',sql)
        self.assertIn('LIMIT 201',sql)
        self.assertIn('pg_index',sql)
        for window in [None,dict(count=201,latestPosition=0,scopeUnknown=False),dict(count=1,latestPosition=0,scopeUnknown=True)]:
            row=private_evidence();row['sourceWindow']=window
            self.assertEqual(self.private(row)['status'],'unknown')

    def test_control_requires_real_owner_evidence_cutover_and_ready_checkpoint_range(self):
        expected=dict(id='control',database='metadata',tenantId='00000000-0000-4000-8000-000000000001',
            evidenceId='00000000-0000-4000-8000-000000000002',manifestSha256='a'*64,
            cutoverId='00000000-0000-4000-8000-000000000003',topic='control',group='control-reader',partition=0)
        row=dict(evidence=dict(id=expected['evidenceId'],source_kind='control',source_tenant_id=expected['tenantId'],organization_id=None,
            cutover_id=expected['cutoverId'],manifest_sha256='a'*64,restore_sha256='b'*64,accepted_at='1970-01-01T00:16:00Z',
            capture_verified_at='1970-01-01T00:15:00Z',history_verified_at='1970-01-01T00:15:00Z',
            consumer_verified_at='1970-01-01T00:15:00Z',restore_verified_at='1970-01-01T00:15:00Z',
            legacy_cutover_accepted_at='1970-01-01T00:14:00Z',retention_before='1970-01-01T00:10:00Z',expires_at='1970-01-01T00:20:00Z'),
            cutover=dict(id=expected['cutoverId'],source_kind='control',source_tenant_id=expected['tenantId'],organization_id=None,
                accepted_at='1970-01-01T00:14:00Z',legacy_stopped_at='1970-01-01T00:13:00Z',
                replacements_verified_at='1970-01-01T00:13:30Z',reconciliation_sha256='c'*64,
                replacement_roles=['control_history'],legacy_consumer_group='legacy-control',
                legacy_final_offsets=[dict(topic='control',partitions=[dict(partition=0,offset='3')])]),
            checkpoint=dict(state='READY',offset='3'))
        group=dict(members=1,partitions=[dict(topic='control',partition=0,start=0,end=4,committed=4)])
        self.assertEqual(self.m.control_coverage(expected,row,group,1000,600)['status'],'healthy')
        for field,value in [('state','QUARANTINED'),('offset','1'),('offset','5')]:
            bad=copy.deepcopy(row);bad['checkpoint'][field]=value
            self.assertEqual(self.m.control_coverage(expected,bad,group,1000,600)['status'],'critical')
        for field,value in [('expires_at','1970-01-01T00:16:20Z'),('manifest_sha256','d'*64)]:
            bad=copy.deepcopy(row);bad['evidence'][field]=value
            self.assertEqual(self.m.control_coverage(expected,bad,group,1000,600)['status'],'critical')
        bad=copy.deepcopy(row);bad['cutover']['replacement_roles']=[]
        self.assertEqual(self.m.control_coverage(expected,bad,group,1000,600)['status'],'critical')


if __name__=='__main__':unittest.main()
