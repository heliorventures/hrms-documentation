"""Bounded operational monitoring; fixtures contain no production identities."""
import copy
from contextlib import contextmanager
import importlib.util
import json
import os
from pathlib import Path
import sys
import shutil
import tempfile
import time
import unittest
import uuid

OPS = Path(__file__).resolve().parents[1] / 'operations'
sys.path.insert(0, str(OPS))


@contextmanager
def state_directory():
    # Windows Python 3.13 mode=0700 ACLs exclude the managed runner token.
    root = Path(__file__).resolve().parents[3] / 'outputs' / 'operations-audit-20261126'
    directory = root / ('monitor-test-' + uuid.uuid4().hex)
    directory.mkdir(mode=0o777 if os.name == 'nt' else 0o700)
    try: yield str(directory)
    finally:
        if directory.resolve().parent != root.resolve(): raise ValueError('UNEXPECTED_TEST_DIRECTORY')
        shutil.rmtree(directory)


def config():
    return dict(version=1, timeoutSeconds=2, deadlineSeconds=10,
                inventorySha256='a' * 64, postgresContainer='pg-test',
                inventory=dict(systemId='123', databases=['metadata'], containers=['pg-test'],
                               slots=[dict(name='source_slot', database='metadata', role='cdc')],
                               connectors=[dict(name='source', host='connect-test', database='metadata',
                                                role='cdc', slot='source_slot', sourceHost='pg-test', tasks=[0])],
                               groups=[dict(name='reader', partitions=[dict(topic='events', partition=0)])],
                               coverage=[]))


def evidence():
    return dict(postgres=dict(systemId='123', databases=['metadata'], connections=4, maxConnections=100,
                             reservedConnections=3, walLimitBytes=-1,
                             slots=[dict(name='source_slot', database='metadata', role='cdc', active=True,
                                         walStatus='reserved', safeWalBytes=None, retainedBytes=0,
                                         restartLsn='0/10', confirmedLsn='0/20', replyMicros='100',
                                         activePid=1, invalidationReason=None)]),
                host=dict(availableBytes=50, totalBytes=100, diskFreeBytes=100 * 1024**3,
                          diskTotalBytes=200 * 1024**3),
                containers=[dict(name='pg-test', running=True, restartCount=0,
                                 memoryBytes=20, memoryLimitBytes=100, rssBytes=15)],
                connectors=[dict(name='source', connector='RUNNING', tasks=[dict(id=0, state='RUNNING')],
                                 database='metadata', role='cdc', slot='source_slot',sourceHost='pg-test')],
                groups=[dict(name='reader', members=1,
                             partitions=[dict(topic='events', partition=0, start=0, end=0, committed=0)])],
                coverage=[])


def backup_receipt():
    return dict(version=1,kind='hrms_backup_manifest',status='CAPTURE_COMPLETE',inventorySha256='a'*64,remoteProof='OFFSITE_HASH_READBACK',
        createdAtUtc='1970-01-01T00:16:00Z',databases=[dict(name='metadata',oid=123,schemas=['public'])],
        databaseProofs=[dict(name='metadata',archive='metadata.dump',proof='metadata-proof.json')],
        files=dict(status='VERIFIED_NO_REFERENCES',references=[]),security=dict(status='CAPTURED',recoveryInputCount=1))


def restore_receipt():
    return dict(version=1,kind='hrms_restore_receipt',status='RESTORE_VERIFIED',manifestSha256='b'*64,
        createdAtUtc='1970-01-01T00:16:00Z',databases=[dict(name='metadata',rowsSequencesObjectsAclDefaultGrants='VERIFIED')],
        files=dict(status='VERIFIED'),security=dict(status='VERIFIED'))


def inventory_boundary():
    return dict(systemIdentifier='123',major=17,databases=[dict(name='metadata',oid=123)],registry=[dict(
        tenant_id='00000000-0000-4000-8000-000000000001',db_type='POSTGRES',db_host='postgres',db_name='metadata',
        schema_name='tenant_fixture',is_active=True,updated_at='2026-11-27 00:00:00+00')])


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((OPS / 'infrastructure_monitor.py').exists(),
                        'Executable infrastructure monitoring is not implemented')
        import infrastructure_monitor
        self.m = infrastructure_monitor

    def test_bounded_control_archive_range_does_not_certify_current_source_catchup(self):
        from unittest.mock import patch
        c=config();scope='00000000-0000-4000-8000-000000000001'
        c['inventory']['controlCoverage']=[dict(id='control',database='metadata',tenantId=scope,
            evidenceId=scope,cutoverId=scope,manifestSha256='a'*64,topic='events',partition=0,group='reader')]
        c['inventory']['privateCoverage']=[dict(id='audit',database='metadata',tenantId=scope,
            schema='tenant_fixture',purpose='audit',sourceGeneration=1,slot='source_slot',topic='events',partition=0,group='reader',
            initialArchives=[dict(table='audit_log',manifestId=scope,sha256='a'*64)])]
        # These owner contracts attest only their named ranges. Even valid
        # historic ranges plus a caught-up broker do not prove that new control
        # source rows have reached that broker.
        proof=dict(status='healthy',code='OWNER_RANGE_ATTESTED',metadata={})
        with patch.object(self.m,'control_coverage',return_value=proof),patch.object(self.m,'private_coverage',return_value=proof):
            result=self.m.evaluate(c,evidence(),{},1000)
        checks={row['id']:row for row in result['checks']}
        self.assertEqual(checks['attestation:controlCoverage:control']['status'],'healthy')
        self.assertEqual(checks.get('control-current:control',{}).get('status'),'unknown')
        self.assertEqual(checks['coverage:control-private']['status'],'unknown')

    def result(self, data=None, previous=None, now=1000):
        return self.m.evaluate(config(), evidence() if data is None else data, previous or {}, now)

    def check(self, result, identifier):
        return next(c for c in result['checks'] if c['id'] == identifier)

    def test_missing_postgres_is_unknown_and_wrong_system_is_immediate_critical(self):
        data = evidence(); data.pop('postgres')
        self.assertEqual(self.check(self.result(data), 'postgres')['status'], 'unknown')
        data = evidence(); data['postgres']['systemId'] = '999'
        self.assertEqual(self.check(self.result(data), 'postgres')['status'], 'critical')

    def test_expected_inventory_is_validated_before_collection(self):
        for change in [dict(databases=[]), dict(systemId='oops'), dict(containers=['pg-test', 'pg-test']),
                       dict(slots=[dict(name='x', database='missing', role='cdc')]),
                       dict(groups=[dict(name='reader', partitions=[])])]:
            c = config(); c['inventory'].update(change)
            with self.subTest(change=change), self.assertRaises(ValueError): self.m.validate(c)

    def test_sustained_host_memory_and_separate_container_accounting(self):
        data = evidence(); data['host']['availableBytes'] = 7
        first = self.result(data)
        self.assertEqual(self.check(first, 'host-memory')['status'], 'warning')
        later = self.result(data, first['samples'], now=1121)
        self.assertEqual(self.check(later, 'host-memory')['status'], 'critical')
        self.assertEqual(self.check(later, 'container:pg-test')['status'], 'healthy')

    def test_missing_memory_and_unlimited_container_are_unknown(self):
        data = evidence(); data['host']['totalBytes'] = 0; data['containers'][0]['memoryLimitBytes'] = 0
        result = self.result(data)
        self.assertEqual(self.check(result, 'host-memory')['status'], 'unknown')
        self.assertEqual(self.check(result, 'container:pg-test')['status'], 'unknown')

    def test_missing_failed_task_and_source_drift_never_healthy(self):
        for field, value in [('tasks', []), ('tasks', [dict(id=0, state='FAILED')]), ('database', 'wrong')]:
            data = evidence(); data['connectors'][0][field] = value
            self.assertEqual(self.check(self.result(data), 'connector:source')['status'], 'critical')

    def test_connector_source_host_drift_fails_even_when_database_role_and_slot_match(self):
        data=evidence();data['connectors'][0]['sourceHost']='other-cluster'
        self.assertEqual(self.check(self.result(data),'connector:source')['status'],'critical')

    def test_missing_group_offset_partition_and_outside_retention_fail(self):
        for update, status in [(dict(committed=None), 'critical'), (dict(committed=-1), 'critical'),
                               (dict(start=2, end=3, committed=0), 'critical'),
                               (dict(end=2, committed=3), 'critical')]:
            data = evidence(); data['groups'][0]['partitions'][0].update(update)
            self.assertEqual(self.check(self.result(data), 'group:reader')['status'], status)
        data = evidence(); data['groups'] = []
        self.assertEqual(self.check(self.result(data), 'group:reader')['status'], 'unknown')
        data = evidence(); data['groups'][0]['partitions'] = []
        self.assertEqual(self.check(self.result(data), 'group:reader')['status'], 'critical')

    def test_zero_offset_is_valid_and_persistent_nonzero_lag_warns(self):
        self.assertEqual(self.check(self.result(), 'group:reader')['status'], 'healthy')
        data = evidence(); data['groups'][0]['partitions'][0]['end'] = 2
        first = self.result(data)
        self.assertEqual(self.check(first, 'group:reader')['status'], 'warning')
        self.assertEqual(self.check(self.result(data, first['samples'], now=1121), 'group:reader')['status'], 'critical')

    def test_slot_null_headroom_uses_configured_limit_and_status(self):
        self.assertEqual(self.check(self.result(), 'slot:source_slot')['status'], 'healthy')
        data = evidence(); data['postgres']['walLimitBytes'] = 1024
        self.assertEqual(self.check(self.result(data), 'slot:source_slot')['status'], 'unknown')
        for status in ['lost', 'unreserved']:
            data['postgres']['slots'][0]['walStatus'] = status
            self.assertEqual(self.check(self.result(data), 'slot:source_slot')['status'], 'critical')

    def test_wal_retention_disk_relative_and_missing_required_slot(self):
        data = evidence(); data['postgres']['slots'][0]['retainedBytes'] = 5 * 1024**3
        self.assertEqual(self.check(self.result(data), 'slot:source_slot')['status'], 'critical')
        data = evidence(); data['postgres']['slots'] = []
        self.assertEqual(self.check(self.result(data), 'slot:source_slot')['status'], 'critical')

    def test_feedback_changes_are_separate_from_business_freshness(self):
        first = self.result()
        data = evidence(); data['postgres']['slots'][0]['replyMicros'] = '101'
        result = self.result(data, first['samples'], now=1060)
        slot = self.check(result, 'slot:source_slot')
        self.assertTrue(slot['metadata']['feedbackChanged'])
        self.assertEqual(self.check(result, 'coverage:control-private')['code'], 'NOT_ATTESTED')

    def test_backup_and_heartbeat_missing_remain_unknown(self):
        result = self.result()
        for identifier in ['backup', 'restore', 'external-heartbeat']:
            self.assertEqual(self.check(result, identifier)['status'], 'unknown')
        self.assertNotEqual(result['status'], 'healthy')

    def test_receipt_checks_inventory_membership_age_and_restore_link(self):
        data = evidence(); data['backup'] = backup_receipt()
        data['backupSha256'] = 'b'*64
        data['restore'] = restore_receipt()
        result = self.result(data)
        self.assertEqual(self.check(result, 'backup')['status'], 'healthy')
        self.assertEqual(self.check(result, 'restore')['status'], 'healthy')
        data['backup']['inventorySha256'] = 'c'*64
        self.assertEqual(self.check(self.result(data), 'backup')['status'], 'critical')

    def test_restore_requires_verified_files_security_and_each_expected_database(self):
        for field,value in [('files',dict(status='INCOMPLETE')),('security',dict(status='INCOMPLETE')),('databases',[])]:
            data=evidence();data.update(backup=backup_receipt(),backupSha256='b'*64,restore=restore_receipt())
            data['restore'][field]=value
            self.assertEqual(self.check(self.result(data),'restore')['status'],'critical')

    def test_coverage_checks_actual_epoch_barriers_and_sticky_checkpoint_states(self):
        from monitor_coverage import evaluate_organization
        expected = dict(id='organization', membershipVersion=2, partitions=[0, 1], topic='events')
        row = dict(markerId='00000000-0000-4000-8000-000000000001', membershipVersion=2,
                   sourceMarkerAt='1970-01-01T00:16:00Z', bootstrapComplete=True, sourceLsn='0/10', cdcLsn='0/20',
                   classification='ACTIVE', expectedPartitions=[0, 1],
                   barriers=[dict(role=r, partition=p, state='READY', offset=10, checkpointOffset=10)
                             for r in ['inbox', 'history', 'reporting'] for p in [0, 1]])
        self.assertEqual(evaluate_organization(expected, row, 1000, 120)['status'], 'healthy')
        for change in [dict(membershipVersion=1), dict(classification='HISTORICAL'), dict(bootstrapComplete=False),
                       dict(sourceMarkerAt='1970-01-01T00:00:00Z'), dict(barriers=row['barriers'][:-1]),
                       dict(cdcLsn=None), dict(expectedPartitions=[0])]:
            bad = dict(row, **change)
            self.assertNotEqual(evaluate_organization(expected, bad, 1000, 120)['status'], 'healthy')
        for state in ['PARTIAL', 'QUARANTINED']:
            bad = copy.deepcopy(row); bad['barriers'][0]['state'] = state
            self.assertEqual(evaluate_organization(expected, bad, 1000, 120)['status'], 'critical')

    def test_untrusted_adapter_fields_do_not_escape_result(self):
        data = evidence(); data['postgres']['password'] = 'SECRET'; data['connectors'][0]['trace'] = 'SECRET'
        result = self.result(data)
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertEqual(result['version'], 1)
        self.assertEqual(result['expectedInventory'], config()['inventory'])

    def test_monitor_run_writes_heartbeat_and_fixed_failure_without_secret(self):
        self.assertTrue(callable(getattr(self.m, 'run', None)), 'Executable monitor run is missing')
        with state_directory() as directory:
            c = config(); c['stateDirectory'] = directory
            result = self.m.run(c, collect=lambda **kw: evidence(), now=1000)
            self.assertEqual(result['version'], 1)
            self.assertEqual(json.loads((Path(directory) / 'state.json').read_text())['lastCompletedAt'], 1000)
            self.assertGreater(len(result['transitions']), 0)

    def test_coverage_cache_is_cadenced_and_never_fabricates_fresh_marker(self):
        from monitor_collectors import Collectors
        c = config(); c['inventory']['coverage'] = [dict(id='o', database='metadata',
            organizationId='00000000-0000-4000-8000-000000000001', tenantId='00000000-0000-4000-8000-000000000002',
            membershipId='00000000-0000-4000-8000-000000000003', membershipVersion=1, topic='events', partitions=[0])]
        collector = Collectors(c, run=lambda *args, **kw: '{}')
        collector.query = lambda *args: (_ for _ in ()).throw(AssertionError('must use cache'))
        prior = dict(o=dict(at=1000, row=dict(id='o', markerId='m', sourceMarkerAt='1970-01-01T00:16:00Z')))
        from job_schedule import configuration_digest
        prior['__configSha256'] = configuration_digest(c)
        self.assertEqual(collector.collect(cached=prior, now=1100)['coverage'][0]['sourceMarkerAt'], '1970-01-01T00:16:00Z')

    def test_config_rejects_arbitrary_adapter_commands_and_unbounded_inventory(self):
        c = config(); c['command'] = 'curl secret'
        with self.assertRaises(ValueError): self.m.validate(c)
        c = config(); c['kafka'] = dict(container='kafka', propertiesFile='/safe;curl')
        with self.assertRaises(ValueError): self.m.validate(c)

    def test_stale_feedback_is_not_business_freshness_and_no_absolute_reply_age(self):
        first = self.result()
        second = self.result(evidence(), first['samples'], now=1120)
        third = self.result(evidence(), second['samples'], now=1240)
        self.assertEqual(self.check(third, 'slot:source_slot')['status'], 'warning')
        self.assertEqual(self.check(third, 'coverage:control-private')['status'], 'unknown')

    def test_healthy_memory_interval_resets_sustained_failure_clock(self):
        good = self.result(now=1000)
        data = evidence(); data['host']['availableBytes'] = 7
        result = self.result(data, good['samples'], now=1121)
        self.assertEqual(self.check(result, 'host-memory')['status'], 'warning')

    def test_explicit_incomplete_receipt_components_cannot_be_healthy(self):
        data = evidence(); data['backup'] = dict(version=1, kind='hrms_backup_manifest', status='CAPTURE_COMPLETE',
            inventorySha256='a'*64, createdAtUtc='1970-01-01T00:16:00Z', databases=[dict(name='metadata',status='FAILED')],
            files=dict(status='INCOMPLETE'), security=dict(status='INCOMPLETE'))
        self.assertEqual(self.check(self.result(data), 'backup')['status'], 'critical')

    def test_confirmed_lsn_regression_is_critical(self):
        first = self.result()
        data = evidence(); data['postgres']['slots'][0]['confirmedLsn'] = '0/10'
        self.assertEqual(self.check(self.result(data, first['samples'], now=1060), 'slot:source_slot')['status'], 'critical')

    def test_organization_collector_uses_read_only_owner_health_not_locking_classification(self):
        from monitor_coverage import organization_sql
        row = dict(organizationId='00000000-0000-4000-8000-000000000001',
                   tenantId='00000000-0000-4000-8000-000000000002',
                   membershipId='00000000-0000-4000-8000-000000000003', membershipVersion=2, topic='events')
        sql = organization_sql(row)
        self.assertIn('organization_capture_healthy', sql)
        self.assertNotIn('organization_capture_marker_classification(', sql)

    def test_clickhouse_tracked_memory_is_distinct_from_cgroup_and_missing_checkpoint_is_unknown(self):
        c = config(); c['clickhouse'] = dict(container='history', configFile='/etc/clickhouse-client/monitor.xml', trackedLimitBytes=100)
        c['inventory']['checkpoints'] = [dict(id='control',kind='control',topic='events',partition=0)]
        data = evidence(); data['clickhouse'] = dict(trackedBytes=95); data['checkpoints'] = []
        result = self.m.evaluate(c, data, {}, 1000)
        self.assertEqual(self.check(result, 'clickhouse-memory')['status'], 'warning')
        self.assertEqual(self.check(result, 'container:pg-test')['status'], 'healthy')
        self.assertEqual(self.check(result, 'checkpoint:control')['status'], 'unknown')

    def test_control_quarantine_fails_and_private_checkpoint_cannot_attest_history(self):
        c = config(); c['inventory']['checkpoints'] = [dict(id='control',kind='control',topic='events',partition=0),
            dict(id='audit',kind='audit',scopeId='00000000-0000-4000-8000-000000000001',sourceGeneration=2,topic='audit',partition=0)]
        data = evidence(); data['checkpoints'] = [dict(id='control',offset='2',state='QUARANTINED'),
                                                dict(id='audit',offset='3',sourceGeneration='2')]
        result = self.m.evaluate(c,data,{},1000)
        self.assertEqual(self.check(result, 'checkpoint:control')['status'], 'critical')
        self.assertEqual(self.check(result, 'checkpoint:audit')['code'], 'CHECKPOINT_OBSERVED_NOT_ATTESTED')

    def test_canonical_backup_manifest_shape_is_accepted_but_explicit_missing_files_fails(self):
        data = evidence(); data['backup'] = dict(version=1, kind='hrms_backup_manifest', status='CAPTURE_COMPLETE',
            inventorySha256='a'*64,remoteProof='OFFSITE_HASH_READBACK', createdAtUtc='1970-01-01T00:16:00Z', databases=[dict(name='metadata',oid=123,schemas=['public'])],
            databaseProofs=[dict(name='metadata',archive='metadata.dump',proof='metadata-proof.json')],
            files=dict(status='VERIFIED_NO_REFERENCES',references=[]),security=dict(status='CAPTURED',recoveryInputCount=1))
        self.assertEqual(self.check(self.result(data), 'backup')['status'],'healthy')
        data['backup']['files']['status']='INCOMPLETE'
        self.assertEqual(self.check(self.result(data), 'backup')['status'],'critical')

    def test_connection_observation_includes_all_server_limits_and_role_aggregates(self):
        data=evidence();data['postgres'].update(normalReservedConnections=0,superuserReservedConnections=3,
            maxWalSenders=10,maxReplicationSlots=10,clients=[dict(database='metadata',role='app',connections=4)])
        observation=self.result(data).get('connectionObservation')
        self.assertIsInstance(observation,dict,'Shared capacity observation is missing')
        self.assertEqual(observation['systemIdentifier'],'123')
        self.assertEqual(observation['observedAtUtc'],'1970-01-01T00:16:40Z')
        self.assertEqual(observation['server'],dict(maxConnections=100,reservedConnections=0,
            superuserReservedConnections=3,maxWalSenders=10,maxReplicationSlots=10))
        self.assertEqual(observation['clients'],[dict(database='metadata',role='app',connections=4)])

    def test_partial_or_wrong_cluster_cannot_export_capacity_observation(self):
        result=self.result()
        self.assertIsNone(result.get('connectionObservation'))
        self.assertEqual(self.check(result,'connection-observation')['status'],'unknown')

    def test_connection_observation_export_is_protected_and_no_partial_file(self):
        self.assertTrue(callable(getattr(self.m,'write_observation',None)),'Protected observation writer missing')
        with state_directory() as directory:
            target=Path(directory)/'observation.json'
            with self.assertRaises(ValueError):self.m.write_observation(target,None)
            self.assertFalse(target.exists())
            data=evidence();data['postgres'].update(connections=0,normalReservedConnections=0,superuserReservedConnections=3,
                maxWalSenders=10,maxReplicationSlots=10,clients=[])
            observation=self.result(data)['connectionObservation']
            self.m.write_observation(target,observation)
            self.assertEqual(json.loads(target.read_text())['kind'],'hrms_connection_observation')
            if os.name!='nt':self.assertEqual(target.stat().st_mode&0o777,0o600)

    def test_live_registry_inventory_detects_new_missing_deactivated_remapped_and_replaced(self):
        c=config();c['inventory'].update(metadataDatabase='metadata',boundary=inventory_boundary())
        baseline=evidence();baseline['inventoryBoundary']=dict(at=1000,**inventory_boundary())
        result=self.m.evaluate(c,baseline,{},1000)
        self.assertEqual(self.check(result,'fleet-inventory')['status'],'healthy')
        cases=[]
        row=inventory_boundary();row['registry']=[];cases.append(row)
        row=inventory_boundary();row['registry'][0]['is_active']=False;cases.append(row)
        row=inventory_boundary();row['registry'][0]['db_name']='other';cases.append(row)
        row=inventory_boundary();row['databases'][0]['oid']=456;cases.append(row)
        row=inventory_boundary();row['registry'].append(dict(row['registry'][0],tenant_id='00000000-0000-4000-8000-000000000002',schema_name='new_schema'));cases.append(row)
        for changed in cases:
            data=evidence();data['inventoryBoundary']=dict(at=1000,**changed)
            self.assertEqual(self.check(self.m.evaluate(c,data,{},1000),'fleet-inventory')['status'],'critical')

    def test_unconfigured_denied_and_stale_registry_inventory_stay_unknown(self):
        result=self.result()
        self.assertEqual(self.check(result,'fleet-inventory')['status'],'unknown')
        c=config();c['inventory'].update(metadataDatabase='metadata',boundary=inventory_boundary())
        self.assertEqual(self.check(self.m.evaluate(c,evidence(),{},1000),'fleet-inventory')['status'],'unknown')
        data=evidence();data['inventoryBoundary']=dict(at=0,**inventory_boundary())
        self.assertEqual(self.check(self.m.evaluate(c,data,{},1000),'fleet-inventory')['status'],'unknown')

    def test_matching_backup_hash_cannot_hide_current_registry_change(self):
        c=config();c['inventory'].update(metadataDatabase='metadata',boundary=inventory_boundary())
        data=evidence();data.update(backup=backup_receipt(),inventoryBoundary=dict(inventory_boundary(),at=1000))
        data['backup']['inventoryBoundary']=inventory_boundary()
        self.assertEqual(self.check(self.m.evaluate(c,data,{},1000),'backup')['status'],'healthy')
        data['inventoryBoundary']['registry'][0]['is_active']=False
        self.assertEqual(self.check(self.m.evaluate(c,data,{},1000),'backup')['status'],'critical')
        data.pop('inventoryBoundary')
        self.assertEqual(self.check(self.m.evaluate(c,data,{},1000),'backup')['status'],'unknown')

    def test_local_test_adapter_receipt_cannot_claim_verified_offsite_backup(self):
        data=evidence();data['backup']=backup_receipt();data['backup'].update(remoteProof='LOCAL_ISOLATED_ADAPTER',isolatedFixture=True)
        self.assertEqual(self.check(self.result(data),'backup')['status'],'unknown')

    def test_inventory_cannot_alias_reserved_internal_coverage_identifiers(self):
        c=config();c['inventory']['coverage']=[dict(id='control-private',database='metadata',
            organizationId='00000000-0000-4000-8000-000000000001',tenantId='00000000-0000-4000-8000-000000000002',
            membershipId='00000000-0000-4000-8000-000000000003',membershipVersion=1,topic='events',partitions=[0])]
        with self.assertRaises(ValueError):self.m.validate(c)


class StateTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((OPS / 'monitor_state.py').exists(), 'Protected transition state is not implemented')
        import monitor_state
        self.m = monitor_state

    def test_failure_dedupe_repeat_recovery_and_receiver_receipts(self):
        with state_directory() as directory:
            delivered = []
            state = self.m.StateStore(Path(directory) / 'state')
            failure = [dict(id='postgres', status='critical', code='PG_UNAVAILABLE')]
            self.assertEqual(len(state.publish(failure, {}, 1000, delivered.append)['transitions']), 1)
            self.assertEqual(state.publish(failure, {}, 1001, delivered.append)['transitions'], [])
            self.assertEqual(len(state.publish(failure, {}, 5000, delivered.append)['transitions']), 1)
            recovery = state.publish([dict(id='postgres', status='healthy', code='OK')], {}, 5001, delivered.append)
            self.assertEqual(recovery['transitions'][0]['event'], 'recovery')
            self.assertEqual(len(delivered), 3)
            self.assertEqual(state.read()['lastCompletedAt'], 5001)

    def test_atomic_protected_bounded_state_and_missing_run(self):
        with state_directory() as directory:
            state = self.m.StateStore(Path(directory) / 'state')
            state.publish([dict(id='x', status='unknown', code='NO_EVIDENCE')], {}, 1000)
            self.assertFalse(self.m.heartbeat(state.read(), 1121, 120)['healthy'])
            self.assertFalse(self.m.heartbeat({}, 1000, 120)['healthy'])
            self.assertLess(state.path.stat().st_size, 262144)
            if os.name != 'nt': self.assertEqual(state.path.stat().st_mode & 0o777, 0o600)

    def test_corrupt_state_does_not_silently_become_healthy(self):
        with state_directory() as directory:
            state = self.m.StateStore(Path(directory) / 'state'); state.directory.mkdir()
            state.path.write_text('{broken')
            with self.assertRaises(ValueError): state.read()

    def test_symlinked_state_file_is_rejected(self):
        if os.name == 'nt': self.skipTest('Windows symlink privilege is not available')
        with state_directory() as directory:
            state = self.m.StateStore(Path(directory) / 'state'); state.directory.mkdir(mode=0o700)
            target = Path(directory) / 'target'; target.write_text('{}'); target.chmod(0o600)
            state.path.symlink_to(target)
            with self.assertRaises(ValueError): state.read()


class CollectorTests(unittest.TestCase):
    def setUp(self):
        self.assertTrue((OPS / 'monitor_collectors.py').exists(), 'Bounded read-only collectors are not implemented')
        import monitor_collectors
        self.m = monitor_collectors

    def test_command_deadline_and_output_cap_are_real_process_limits(self):
        runner = self.m.Runner(timeout=0.15, deadline=1, max_bytes=1024)
        started = time.monotonic()
        with self.assertRaises(self.m.CollectionError): runner.run([sys.executable, '-c', 'import time;time.sleep(10)'])
        self.assertLess(time.monotonic() - started, 3)
        runner = self.m.Runner(timeout=2, deadline=3, max_bytes=1024)
        with self.assertRaises(self.m.CollectionError): runner.run([sys.executable, '-c', 'print("x"*1000000)'])

    def test_timeout_kills_descendant_with_inherited_stdout_and_joins_reader(self):
        import threading
        from unittest.mock import patch
        caught = []
        source = 'import subprocess,sys,time;subprocess.Popen([sys.executable,"-c","import time;time.sleep(8)"]);print("spawned",flush=True);time.sleep(8)'
        runner = self.m.Runner(timeout=1,deadline=2)
        before = {t.ident for t in threading.enumerate()}
        started=time.monotonic()
        with patch.object(threading,'excepthook',side_effect=lambda args:caught.append(args)):
            with self.assertRaises(self.m.CollectionError): runner.run([sys.executable,'-c',source])
            time.sleep(.1)
        self.assertLess(time.monotonic()-started,3,'Descendant bypassed the command deadline')
        alive = [t for t in threading.enumerate() if t.ident not in before]
        self.assertEqual(alive,[], 'Timed-out process left a blocked stdout reader')
        self.assertEqual(caught,[], 'Reader raced closed stdout after process timeout')

    def test_exited_parent_still_reaps_owned_descendant_and_reader(self):
        import threading
        from unittest.mock import patch
        source='import subprocess,sys;subprocess.Popen([sys.executable,"-c","import time;time.sleep(8)"]);print("spawned",flush=True)'
        runner=self.m.Runner(timeout=2,deadline=3)
        before={t.ident for t in threading.enumerate()}
        with patch.object(self.m.Runner,'stop',wraps=self.m.Runner.stop) as stop:
            with self.assertRaises(self.m.CollectionError):runner.run([sys.executable,'-c',source])
            self.assertTrue(stop.called,'Exited parent bypassed owned process-group cleanup')
        self.assertEqual([t for t in threading.enumerate() if t.ident not in before],[],
                         'Exited parent left its descendant stdout reader alive')

    def test_successful_parent_cannot_leave_a_background_child_with_detached_output(self):
        from unittest.mock import patch
        with state_directory() as directory:
            marker=Path(directory)/'unexpected-background-write'
            child='import time,pathlib;time.sleep(.7);pathlib.Path('+repr(str(marker))+').write_text("orphan")'
            source='import subprocess,sys;subprocess.Popen([sys.executable,"-c",'+repr(child)+'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);print("done",flush=True)'
            with patch.object(self.m.Runner,'stop',wraps=self.m.Runner.stop) as stop:
                self.assertEqual(self.m.Runner(timeout=2,deadline=3).run([sys.executable,'-c',source]).strip(),'done')
                self.assertTrue(stop.called,'Successful parent bypassed owned process-group cleanup')
            time.sleep(.9)
            self.assertFalse(marker.exists(),'Owned child escaped command lifetime')

    def test_pg_collects_fixed_metadata_under_read_only_transaction(self):
        calls = []
        def run(args, input=None):
            calls.append((args, input)); return json.dumps(evidence()['postgres'])
        collector = self.m.Collectors(config(), run=run)
        self.assertEqual(collector.postgres()['systemId'], '123')
        args, sql = calls[0]
        self.assertIn('READ ONLY', sql)
        self.assertIn("statement_timeout='5s'", sql)
        self.assertNotIn('query,', sql)
        self.assertNotIn('pg_terminate', sql)
        self.assertIn('psql', ' '.join(args))
        self.assertNotIn('PASSWORD', ' '.join(args))

    def test_kafka_collects_members_commits_and_retention_without_mutation(self):
        c = config(); c['kafka'] = dict(container='kafka-test', propertiesFile='/etc/kafka/secrets/admin.properties')
        calls = []
        def run(args, input=None):
            calls.append(args)
            if '--state' in args: return 'GROUP COORDINATOR ASSIGNMENT-STRATEGY STATE #MEMBERS\nreader 1 range Stable 1\n'
            if '--describe' in args: return 'GROUP TOPIC PARTITION CURRENT-OFFSET LOG-END-OFFSET LAG CONSUMER-ID HOST CLIENT-ID\nreader events 0 0 0 0 c h id\n'
            return 'events:0:0\n'
        collector = self.m.Collectors(c, run=run)
        group = collector.group(c['inventory']['groups'][0])
        self.assertEqual(group['partitions'][0], dict(topic='events', partition=0, start=0, end=0, committed=0))
        self.assertEqual(group['members'], 1)
        self.assertEqual(len(calls), 4)
        self.assertFalse(any(flag in sum(calls, []) for flag in ['--reset-offsets', '--execute', '--delete']))

    def test_collector_failure_is_fixed_unknown_without_raw_error(self):
        def run(*args, **kwargs): raise RuntimeError('SECRET SQL PASSWORD')
        result = self.m.Collectors(config(), run=run).collect()
        self.assertNotIn('SECRET', json.dumps(result))
        self.assertNotIn('postgres', result)

    def test_clickhouse_collector_reads_only_fixed_metadata_and_checkpoint_columns(self):
        c = config(); c['clickhouse'] = dict(container='history', configFile='/etc/clickhouse-client/monitor.xml', trackedLimitBytes=100)
        calls = []
        def run(args,input=None):
            calls.append(args)
            return '{"offset":"2","state":"QUARANTINED"}\n'
        collector = self.m.Collectors(c,run=run)
        self.assertTrue(callable(getattr(collector,'checkpoint',None)), 'Fixed owner checkpoint collector missing')
        row = collector.checkpoint(dict(id='control',kind='control',topic='events',partition=0))
        self.assertEqual(row['state'],'QUARANTINED')
        self.assertIn('--readonly=2',calls[0])
        self.assertNotIn('raw_source',' '.join(calls[0]))
        self.assertNotIn('password',' '.join(calls[0]).lower())


if __name__ == '__main__': unittest.main()
