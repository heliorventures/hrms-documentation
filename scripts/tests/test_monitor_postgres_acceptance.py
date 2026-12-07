"""Real fixed-query acceptance on a disposable native PG cluster only.

Run explicitly; never consult DATABASE_URL, .env, production services or sockets.
No installed native PostgreSQL means an explicit skip, not fabricated evidence.
"""
import json
import os
import re
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import unittest
import uuid
import xml.etree.ElementTree as ET

OPS = Path(__file__).resolve().parents[1] / 'operations'
sys.path.insert(0, str(OPS))
from monitor_collectors import Collectors, Runner
from monitor_coverage import organization_sql
from monitor_inventory import boundary_sql,compare_boundary
from monitor_attestation_sql import private_sql

BIN = Path('C:/Program Files/PostgreSQL/17/bin') if os.name == 'nt' else Path('/usr/lib/postgresql/17/bin')
SUFFIX = '.exe' if os.name == 'nt' else ''
RUN_NATIVE='--run-native'in sys.argv
if RUN_NATIVE:sys.argv.remove('--run-native')


@unittest.skipUnless(RUN_NATIVE and (BIN / ('initdb'+SUFFIX)).is_file(), 'Explicit --run-native with native PostgreSQL 17 is required')
class NativeMonitorAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = Path(__file__).resolve().parents[3] / 'outputs' / 'operations-audit-20261126'
        cls.directory = cls.base / ('monitor-pg-'+uuid.uuid4().hex)
        cls.directory.mkdir(mode=0o777 if os.name == 'nt' else 0o700)
        cls.data = cls.directory / 'data'; cls.started = False
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0)); cls.port = probe.getsockname()[1]
        try:
            cls.command('initdb', ['-D', str(cls.data), '-U', 'monitor_fixture', '-A', 'trust', '--no-locale', '--no-sync', '--encoding=UTF8'])
            cls.command('pg_ctl', ['-D', str(cls.data), '-l', str(cls.directory / 'postgres.log'),
                '-o', f'-p {cls.port} -h 127.0.0.1 -c max_connections=20 -c wal_level=logical -c max_replication_slots=2 -c max_wal_senders=2',
                '-w', 'start'])
            cls.started = True
            cls.sql('CREATE DATABASE metadata;')
        except Exception:
            cls.tearDownClass(); raise

    @classmethod
    def command(cls, name, args, input=None,budget=180):
        executable = str(BIN / (name+SUFFIX))
        clean_env = {k:v for k,v in os.environ.items() if not k.upper().startswith('PG')}
        if name == 'pg_ctl':
            # pg_ctl's server must own log handles, never the collector stdout pipe.
            result = subprocess.run([executable,*args],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,timeout=180,env=clean_env,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
            if result.returncode: raise RuntimeError('ISOLATED_PG_CONTROL_FAILED')
            return ''
        return Runner(timeout=budget,deadline=budget+5).run([executable,*args],input=input,env=clean_env)

    @classmethod
    def sql(cls, sql, database='postgres',budget=180):
        return cls.command('psql', ['-X', '--no-password', '-qAt', '-v', 'ON_ERROR_STOP=1',
            '-h', '127.0.0.1', '-p', str(cls.port), '-U', 'monitor_fixture', '-d', database], input=sql,budget=budget)

    @classmethod
    def tearDownClass(cls):
        if getattr(cls, 'started', False): cls.command('pg_ctl', ['-D', str(cls.data), '-m', 'fast', '-w', 'stop'])
        if cls.directory.resolve().parent != cls.base.resolve(): raise ValueError('UNEXPECTED_FIXTURE_DIRECTORY')
        if cls.directory.exists(): shutil.rmtree(cls.directory)

    def collector(self):
        c = dict(version=1, timeoutSeconds=5, deadlineSeconds=10, postgresContainer='isolated-fixture',
            inventory=dict(systemId='1', databases=['metadata'], containers=['isolated-fixture'],
                           slots=[], connectors=[], groups=[], coverage=[]))
        def local_transport(args, input=None):
            # Exercise unchanged production SQL; only replace Docker socket transport.
            return self.sql(input,args[-1],budget=10)
        return Collectors(c, run=local_transport)

    def test_real_postgres_identity_connections_wal_and_no_write_side_effects(self):
        collector = self.collector()
        first = collector.postgres()
        self.assertRegex(first['systemId'], '^[0-9]+$')
        self.assertEqual(first['databases'], ['metadata'])
        self.assertEqual(first['maxConnections'], 20)
        self.assertGreaterEqual(first['connections'], 1)
        self.assertEqual(first['walLimitBytes'], -1)
        self.assertEqual(first['slots'], [])
        self.assertEqual(first['superuserReservedConnections'],3)
        self.assertEqual(first['normalReservedConnections'],0)
        self.assertEqual(first['maxWalSenders'],2)
        self.assertEqual(first['maxReplicationSlots'],2)
        self.assertTrue(any(c['role']=='monitor_fixture'for c in first['clients']))
        self.assertEqual(self.sql("SELECT count(*) FROM pg_replication_slots;").strip(), '0')
        # A SQL write fails under the exact production wrapper, proving read-only enforcement.
        with self.assertRaises(Exception): collector.query('CREATE TABLE forbidden_monitor_write(id int);')
        self.assertEqual(self.sql("SELECT to_regclass('public.forbidden_monitor_write') IS NULL;").strip(), 't')

    def test_private_accepted_evidence_query_reads_canonical_tables_and_detects_source_advance(self):
        owner=Path(__file__).resolve().parents[3]/'hrms-database'/'changelog'/'migrations'/'0125_private_event_source'/'private_event_source.xml'
        if not owner.is_file():self.skipTest('Owner private schema unavailable')
        source=owner.read_text(encoding='utf-8');tables=[]
        for name in ['private_source_cutover','private_capture_source_marker','private_capture_pulse','private_capture_evidence']:
            tables.append(re.search(r'CREATE TABLE "\$\{schema\}"\.'+name+r' \([\s\S]*?\n\);',source).group().replace('${schema}','tenant_fixture'))
        self.sql('CREATE SCHEMA tenant_fixture;'+''.join(tables)+"""
          CREATE TABLE tenant_fixture.company_event_outbox(id uuid,source_tenant_id uuid,source_position bigint,event_stream text,event_envelope jsonb);
          CREATE UNIQUE INDEX organization_outbox_source_position ON tenant_fixture.company_event_outbox(source_position);
          INSERT INTO tenant_fixture.private_source_cutover(tenant_id,producer_generation)
            VALUES('00000000-0000-4000-8000-000000000001',2);
          INSERT INTO tenant_fixture.private_capture_source_marker(id,tenant_id,producer_generation,through_position,source_lsn)
            VALUES('00000000-0000-4000-8000-000000000007','00000000-0000-4000-8000-000000000001',2,0,'0/10');
          INSERT INTO tenant_fixture.private_capture_evidence(id,source_marker_id,source_lsn,tenant_id,purpose,producer_generation,
            through_position,expected_partitions,covered_partitions,archive_sha256,restore_sha256,restore_verified_at,
            accepted_at,expires_at,accepted_by,acceptance_sha256)
            VALUES('00000000-0000-4000-8000-000000000006','00000000-0000-4000-8000-000000000007','0/10',
              '00000000-0000-4000-8000-000000000001','audit',2,0,1,1,repeat('a',64),repeat('a',64),
              now()-interval '1 second',now(),now()+interval '5 minutes','fixture',repeat('b',64));""",'metadata')
        row=dict(schema='tenant_fixture',tenantId='00000000-0000-4000-8000-000000000001',purpose='audit',sourceGeneration=2)
        collector=self.collector();actual=collector.query(private_sql(row),'metadata')
        self.assertEqual(actual['sourceWindow']['latestPosition'],0)
        self.assertEqual(actual['evidence']['covered_partitions'],1)
        self.sql("INSERT INTO tenant_fixture.company_event_outbox VALUES('00000000-0000-4000-8000-000000000008','00000000-0000-4000-8000-000000000001',1,'audit','{}');",'metadata')
        self.assertEqual(collector.query(private_sql(row),'metadata')['sourceWindow']['latestPosition'],1)

    def test_operator_metadata_window_uses_canonical_0134_index_and_pulse_identity(self):
        migrations=Path(__file__).resolve().parents[3]/'hrms-database'/'changelog'/'migrations'
        source_path=migrations/'0124_private_event_control'/'private_event_control.xml'
        index_path=migrations/'0134_monitor_source_positions'/'monitor_source_positions.xml'
        if not source_path.is_file()or not index_path.is_file():self.skipTest('Canonical operator/index migrations unavailable')
        source=source_path.read_text(encoding='utf-8');tables=[]
        for name in ['private_source_cutover','private_capture_source_marker','private_capture_pulse','private_capture_evidence']:
            tables.append(re.search(r'CREATE TABLE kabipay_ops\.'+name+r' \([\s\S]*?\n\);',source).group())
        self.sql('CREATE SCHEMA kabipay_ops;'+''.join(tables)+"""
          CREATE TABLE kabipay_ops.organization_outbox(id uuid PRIMARY KEY,source_tenant_id uuid,source_position bigint,event_stream text);
          INSERT INTO kabipay_ops.private_source_cutover(tenant_id,producer_generation)
            VALUES('00000000-0000-4000-8000-000000000001',2);
          INSERT INTO kabipay_ops.private_capture_source_marker(id,tenant_id,producer_generation,through_position,source_lsn)
            VALUES('00000000-0000-4000-8000-000000000007','00000000-0000-4000-8000-000000000001',2,0,'0/10');
          INSERT INTO kabipay_ops.private_capture_evidence(id,source_marker_id,source_lsn,tenant_id,purpose,producer_generation,
            through_position,expected_partitions,covered_partitions,archive_sha256,restore_sha256,restore_verified_at,
            accepted_at,expires_at,accepted_by,acceptance_sha256)
            VALUES('00000000-0000-4000-8000-000000000006','00000000-0000-4000-8000-000000000007','0/10',
              '00000000-0000-4000-8000-000000000001','operator_audit',2,0,1,1,repeat('a',64),repeat('a',64),
              now()-interval '1 second',now(),now()+interval '5 minutes','fixture',repeat('b',64));""",'metadata')
        row=dict(schema='kabipay_ops',tenantId='00000000-0000-4000-8000-000000000001',purpose='operator_audit',sourceGeneration=2)
        collector=self.collector()
        self.assertIsNone(collector.query(private_sql(row),'metadata')['sourceWindow'])
        namespace={'db':'http://www.liquibase.org/xml/ns/dbchangelog'}
        changeset=ET.parse(index_path).getroot().find('db:changeSet',namespace)
        self.assertEqual(changeset.get('runInTransaction'),'false')
        for sql in changeset.findall('db:sql',namespace):self.sql(sql.text,'metadata')
        empty=collector.query(private_sql(row),'metadata')['sourceWindow']
        self.assertEqual(empty,dict(count=0,latestPosition=0,scopeUnknown=False))
        self.sql("""INSERT INTO kabipay_ops.organization_outbox VALUES('00000000-0000-4000-8000-000000000008',NULL,1,'operator_audit');
          INSERT INTO kabipay_ops.private_capture_pulse(marker_id,purpose,event_id,published_position,frame_sha256)
            VALUES('00000000-0000-4000-8000-000000000007','operator_audit','00000000-0000-4000-8000-000000000008',1,repeat('a',64));""",'metadata')
        pulse=collector.query(private_sql(row),'metadata')['sourceWindow']
        self.assertEqual(pulse,dict(count=1,latestPosition=0,scopeUnknown=False))
        self.sql("INSERT INTO kabipay_ops.organization_outbox VALUES('00000000-0000-4000-8000-000000000009',NULL,2,'operator_audit');",'metadata')
        self.assertTrue(collector.query(private_sql(row),'metadata')['sourceWindow']['scopeUnknown'])

    def test_real_organization_marker_and_sticky_checkpoints(self):
        expected = dict(id='o', database='metadata', organizationId='00000000-0000-4000-8000-000000000001',
            tenantId='00000000-0000-4000-8000-000000000002', membershipId='00000000-0000-4000-8000-000000000003',
            membershipVersion=2, topic='events', partitions=[0])
        # Narrow fixture mirrors the exact columns consumed by the existing owner contracts.
        owner = Path(__file__).resolve().parents[3] / 'hrms-database' / 'changelog' / 'migrations' / '0120_organization_capture_lifecycle' / 'organization_capture_lifecycle.xml'
        if not owner.is_file(): self.skipTest('Owner migration source unavailable for real contract acceptance')
        source = owner.read_text(encoding='utf-8')
        tables = []
        for name in ['organization_consumer_checkpoint', 'organization_capture_marker', 'organization_capture_barrier']:
            tables.append(re.search(r'CREATE TABLE kabipay_ops\.'+name+r' \([\s\S]*?\n\);', source).group())
        health = re.search(r'CREATE FUNCTION kabipay_ops\.organization_capture_healthy\([\s\S]*?\$fn\$;', source).group()
        self.sql("""CREATE SCHEMA IF NOT EXISTS kabipay_ops;
          CREATE TABLE kabipay_ops.organization(id uuid,status text);
          CREATE TABLE kabipay_ops.tenant(id uuid,status text,is_deleted boolean);
          CREATE TABLE kabipay_ops.organization_company(id uuid,organization_id uuid,tenant_id uuid,version bigint,
            installed_version bigint,runtime_status text,status text,effective_from timestamptz,effective_to timestamptz);
          CREATE TABLE kabipay_ops.organization_company_capture(organization_id uuid,source_tenant_id uuid,
            acceptance_status text,bootstrap_complete boolean,membership_id uuid,membership_version bigint,topic text,expected_partitions int[]);
          """ + '\n'.join(tables) + '\n' + health + """
          CREATE ROLE organization_projection_reader;
          GRANT USAGE ON SCHEMA kabipay_ops TO organization_projection_reader;
          GRANT SELECT ON kabipay_ops.organization_capture_marker,kabipay_ops.organization_capture_barrier,
            kabipay_ops.organization_consumer_checkpoint,kabipay_ops.organization_company_capture TO organization_projection_reader;
          GRANT EXECUTE ON FUNCTION kabipay_ops.organization_capture_healthy(uuid,uuid,text[],integer) TO organization_projection_reader;
          ALTER TABLE kabipay_ops.organization_consumer_checkpoint ENABLE ROW LEVEL SECURITY;
          ALTER TABLE kabipay_ops.organization_capture_barrier ENABLE ROW LEVEL SECURITY;
          CREATE POLICY organization_checkpoint_role ON kabipay_ops.organization_consumer_checkpoint USING (current_user='organization_projection_reader');
          CREATE POLICY organization_barrier_role ON kabipay_ops.organization_capture_barrier USING (current_user='organization_projection_reader');
          INSERT INTO kabipay_ops.organization VALUES('00000000-0000-4000-8000-000000000001','ACTIVE');
          INSERT INTO kabipay_ops.tenant VALUES('00000000-0000-4000-8000-000000000002','ACTIVE',false);
          INSERT INTO kabipay_ops.organization_company VALUES('00000000-0000-4000-8000-000000000003',
            '00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002',2,2,'ACTIVE','ACTIVE',now()-interval '1 day',NULL);
          INSERT INTO kabipay_ops.organization_company_capture VALUES('00000000-0000-4000-8000-000000000001',
            '00000000-0000-4000-8000-000000000002','ACCEPTED',true,'00000000-0000-4000-8000-000000000003',2,'events',ARRAY[0]);
          INSERT INTO kabipay_ops.organization_capture_marker(marker_id,organization_id,source_tenant_id,membership_id,
            membership_version,topic,source_marker_at,source_lsn,cdc_lsn,expected_partitions,bootstrap_complete)
            VALUES('00000000-0000-4000-8000-000000000004',
            '00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002',
            '00000000-0000-4000-8000-000000000003',2,'events',now(),'0/10','0/20',ARRAY[0],true);
          INSERT INTO kabipay_ops.organization_capture_barrier(marker_id,consumer_role,partition_id,kafka_offset)
            SELECT '00000000-0000-4000-8000-000000000004',r,0,10
            FROM unnest(ARRAY['inbox','history','reporting']) r;
          INSERT INTO kabipay_ops.organization_consumer_checkpoint(consumer_role,organization_id,source_tenant_id,
            topic,partition_id,kafka_offset,state) SELECT r,
            '00000000-0000-4000-8000-000000000001','00000000-0000-4000-8000-000000000002','events',0,10,'READY'
            FROM unnest(ARRAY['inbox','history','reporting']) r;""", 'metadata')
        actual = self.collector().query('SET LOCAL ROLE organization_projection_reader; '+organization_sql(expected), 'metadata')
        self.assertEqual(actual['membershipVersion'], 2)
        self.assertEqual(len(actual['barriers']), 3)
        self.assertTrue(all(b['state'] == 'READY' for b in actual['barriers']))
        self.assertEqual(actual['classification'], 'ACTIVE')
        self.sql("UPDATE kabipay_ops.organization_consumer_checkpoint SET state='QUARANTINED' WHERE consumer_role='history';", 'metadata')
        actual = self.collector().query('SET LOCAL ROLE organization_projection_reader; '+organization_sql(expected), 'metadata')
        self.assertEqual(next(b for b in actual['barriers'] if b['role'] == 'history')['state'], 'QUARANTINED')
        self.assertEqual(actual['classification'], 'NONE')

    def test_registry_admission_deactivation_remap_and_database_replacement(self):
        owner=Path(__file__).resolve().parents[3]/'hrms-database'/'changelog'/'migrations'/'0002_control_plane'/'control_plane.xml'
        if not owner.is_file():self.skipTest('Owner control-plane schema is unavailable')
        table=next(e for e in ET.parse(owner).getroot().iter()if e.tag.endswith('createTable')and e.get('tableName')=='tenant_database')
        columns=[]
        for column in table:
            if not column.tag.endswith('column'):continue
            sql='"'+column.get('name')+'" '+column.get('type')
            for field in ['defaultValue','defaultValueBoolean','defaultValueComputed']:
                if column.get(field)is not None:
                    value=column.get(field)
                    sql+=' DEFAULT '+("'"+value.replace("'","''")+"'"if field=='defaultValue'else value)
            for constraint in column:
                if constraint.get('nullable')=='false':sql+=' NOT NULL'
                if constraint.get('primaryKey')=='true':sql+=' PRIMARY KEY'
                if constraint.get('unique')=='true':sql+=' UNIQUE'
            columns.append(sql)
        self.sql('CREATE SCHEMA IF NOT EXISTS kabipay_ops; CREATE TABLE kabipay_ops.tenant_database('+','.join(columns)+');','metadata')
        self.sql("""INSERT INTO kabipay_ops.tenant_database(id,tenant_id,db_host,db_name,schema_name)
            VALUES('00000000-0000-4000-8000-000000000010','00000000-0000-4000-8000-000000000002','postgres','metadata','tenant_fixture');""",'metadata')
        self.sql('CREATE DATABASE company_fixture;')
        sql=boundary_sql(['metadata','company_fixture']);collector=self.collector()
        expected=collector.query(sql,'metadata')
        def observed():return dict(collector.query(sql,'metadata'),at=1000)
        self.assertEqual(compare_boundary(expected,observed(),1000,300)['status'],'healthy')
        self.sql("UPDATE kabipay_ops.tenant_database SET is_active=false;",'metadata')
        self.assertEqual(compare_boundary(expected,observed(),1000,300)['metadata']['changes'][0]['code'],'BINDING_DEACTIVATED')
        self.sql("UPDATE kabipay_ops.tenant_database SET is_active=true,db_name='company_fixture';",'metadata')
        self.assertEqual(compare_boundary(expected,observed(),1000,300)['metadata']['changes'][0]['code'],'BINDING_REMAPPED')
        self.sql("UPDATE kabipay_ops.tenant_database SET db_name='metadata'; INSERT INTO kabipay_ops.tenant_database(id,tenant_id,db_host,db_name,schema_name) VALUES('00000000-0000-4000-8000-000000000011','00000000-0000-4000-8000-000000000003','postgres','metadata','new_tenant');",'metadata')
        self.assertEqual(compare_boundary(expected,observed(),1000,300)['metadata']['changes'][0]['code'],'BINDING_ADDED')
        self.sql("DELETE FROM kabipay_ops.tenant_database WHERE schema_name='new_tenant';",'metadata')
        self.sql('DROP DATABASE company_fixture; CREATE DATABASE company_fixture;')
        self.assertEqual(compare_boundary(expected,observed(),1000,300)['metadata']['changes'][0]['code'],'DATABASE_REPLACED')


if __name__ == '__main__': unittest.main()
