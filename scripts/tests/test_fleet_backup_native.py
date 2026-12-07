"""Real native PostgreSQL acceptance, entirely synthetic, local and disposable."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock
import uuid

ROOT = Path(__file__).resolve().parents[3]
RUNNER = ROOT / 'hrms-documentation/deploy/hrms/backup-runner'
sys.path.insert(0, str(RUNNER))
PG_BIN = os.environ.get('HRMS_TEST_PG_BIN', r'C:\Program Files\PostgreSQL\17\bin')


@unittest.skipUnless(Path(PG_BIN, 'initdb.exe' if os.name=='nt' else 'initdb').exists(), 'native PostgreSQL tools absent')
class NativeFleetAcceptance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ['PATH'] = PG_BIN + os.pathsep + os.environ['PATH']
        import fleet_backup
        cls.mod = fleet_backup
        cls.root = ROOT / 'outputs' / ('backup-native-' + uuid.uuid4().hex)
        cls.root.mkdir(parents=True)
        cls.data = cls.root / 'source-cluster'
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0)); cls.port = sock.getsockname()[1]
        cls.env = {k:v for k,v in os.environ.items() if not k.upper().startswith('PG')}
        cls.env.update(PGHOST='127.0.0.1', PGPORT=str(cls.port), PGUSER='fixture_owner', PGSSLMODE='disable')
        cls.tool_run(['initdb','-D',str(cls.data),'-U','fixture_owner','-A','trust','--encoding=UTF8','--no-locale','--no-sync'])
        cls.tool_run(['pg_ctl','-D',str(cls.data),'-l',str(cls.root/'source.log'),'-w','start','-o', '-h 127.0.0.1 -p '+str(cls.port)+' -c max_connections=12'])
        cls.addClassCleanup(cls.tool_run, ['pg_ctl','-D',str(cls.data),'-w','-m','fast','stop'])
        cls.sql('postgres', 'CREATE ROLE tenant_a; CREATE ROLE tenant_b; CREATE ROLE maintenance; GRANT tenant_a TO maintenance; GRANT tenant_b TO maintenance; CREATE DATABASE fixture_metadata; CREATE DATABASE fixture_a; CREATE DATABASE fixture_b;')
        cls.sql('postgres', 'CREATE ROLE z_delegate SUPERUSER; CREATE ROLE delegate_member; GRANT tenant_b TO z_delegate WITH ADMIN TRUE, INHERIT FALSE, SET FALSE; GRANT tenant_b TO delegate_member WITH ADMIN FALSE, INHERIT FALSE, SET TRUE GRANTED BY z_delegate; ALTER ROLE tenant_a IN DATABASE fixture_a SET statement_timeout=1234; ALTER ROLE maintenance IN DATABASE fixture_a SET statement_timeout=2345;')
        cls.sql('fixture_metadata', "CREATE SCHEMA kabipay_ops; CREATE TABLE kabipay_ops.tenant_database(tenant_id text,db_type text,db_host text,db_name text,schema_name text,is_active boolean,updated_at timestamptz); INSERT INTO kabipay_ops.tenant_database VALUES ('a','POSTGRES','127.0.0.1','fixture_a','company_a',true,'2026-11-27Z'),('b','POSTGRES','127.0.0.1','fixture_b','company_b',true,'2026-11-27Z');")
        for letter in ('a','b'):
            schema='company_'+letter; role='tenant_'+letter
            sql=f"""CREATE SCHEMA {schema} AUTHORIZATION fixture_owner;
CREATE TABLE {schema}.private_data(id bigserial PRIMARY KEY, payload text); INSERT INTO {schema}.private_data(payload) VALUES ('synthetic {letter}'),('line one' || chr(10) || 'line two');
ALTER TABLE {schema}.private_data ADD COLUMN raw_json json;
UPDATE {schema}.private_data SET raw_json=concat(chr(123),chr(10),'"one":1,',chr(10),'"two":2',chr(10),chr(125))::json;
CREATE TABLE {schema}.restricted(id int); INSERT INTO {schema}.restricted VALUES(9);
CREATE TABLE {schema}.file_storage(id text,provider text,bucket text,storage_path text,file_size_bytes bigint);
INSERT INTO {schema}.file_storage VALUES('file-{letter}','LOCAL',NULL,'{letter}.txt',9);
CREATE TABLE {schema}.automated_notification_occurrence(id uuid PRIMARY KEY,tenant_id uuid,event_type text,employee_id uuid,event_date date,recipient_user_id uuid,notification_id uuid,created_at timestamptz,UNIQUE(tenant_id,event_type,employee_id,event_date,recipient_user_id));
INSERT INTO {schema}.automated_notification_occurrence VALUES ('00000000-0000-0000-0000-000000000001','00000000-0000-0000-0000-000000000002','SYNTHETIC','00000000-0000-0000-0000-000000000003','2026-11-27','00000000-0000-0000-0000-000000000004','00000000-0000-0000-0000-000000000005','2026-11-27Z');
REVOKE ALL ON SCHEMA {schema} FROM PUBLIC; GRANT USAGE ON SCHEMA {schema} TO {role},maintenance;
GRANT SELECT ON {schema}.private_data TO {role};
GRANT INSERT ON {schema}.automated_notification_occurrence TO maintenance;
GRANT SELECT(id,tenant_id,event_type,employee_id,event_date,recipient_user_id) ON {schema}.automated_notification_occurrence TO maintenance;
GRANT SELECT ON {schema}.private_data TO maintenance;
ALTER DEFAULT PRIVILEGES IN SCHEMA {schema} GRANT SELECT ON TABLES TO {role};
CREATE VIEW {schema}.sample_view AS SELECT id FROM {schema}.private_data;
CREATE FUNCTION {schema}.sample_fn() RETURNS integer LANGUAGE sql AS 'SELECT 1';
ALTER TABLE {schema}.restricted ENABLE ROW LEVEL SECURITY;
CREATE POLICY no_access ON {schema}.restricted USING(false);
"""
            cls.sql('fixture_'+letter,sql)
        passfile=cls.root/'dummy-pgpass'; passfile.write_text('127.0.0.1:*:*:fixture_owner:synthetic-unused\n'); passfile.chmod(0o600)
        snapshot=cls.root/'approved-snapshot'; snapshot.mkdir()
        for letter in ('a','b'):
            (snapshot/(letter+'.txt')).write_bytes(b'fixture-'+letter.encode())
        approval=cls.root/'snapshot-approval'; approval.write_text('Synthetic immutable fixture snapshot; no application writers.'); approval.chmod(0o600)
        key=cls.root/'dummy-event-key'; key.write_text('SYNTHETIC-KEY-NOT-PRODUCTION'); key.chmod(0o600)
        identity=cls.sql('postgres','SELECT system_identifier FROM pg_control_system()').strip()
        approval.write_text(json.dumps({'kind':'hrms_file_snapshot_approval','version':1,'consistency':'APPROVED_MATCHING_STORAGE_SNAPSHOT','snapshotId':'synthetic-immutable-v1','sourceSystemIdentifier':identity,'root':str(snapshot)}))
        cls.config={'version':1,'mode':'fleet','systemIdentifier':identity,'postgresMajor':17,
                    'connection':{'host':'127.0.0.1','port':cls.port,'user':'fixture_owner','passFile':str(passfile),'sslMode':'disable'},
                    'databases':[{'name':'fixture_metadata','kind':'metadata','schemas':['public','kabipay_ops']},
                                 {'name':'fixture_a','kind':'company','schemas':['public','company_a'],'tenantSchemas':['company_a']},
                                 {'name':'fixture_b','kind':'company','schemas':['public','company_b'],'tenantSchemas':['company_b']}],
                    'files':{'mode':'snapshot','root':str(snapshot),'approvalFile':str(approval)},
                    'securityInputs':[{'id':'dummy-event-key','path':str(key)}],
                    'remote':{'kind':'local','root':str(cls.root/'local-download-adapter'),'isolatedFixture':True},
                    'workRoot':str(cls.root/'captures'),'minimumFreeBytes':1,'deadlineSeconds':180,
                    'verification':[{'database':'fixture_'+letter,'role':'maintenance','positiveRead':['company_'+letter,'private_data'],
                                     'deniedRead':['company_'+letter,'restricted'],'deniedWrite':['company_'+letter,'restricted'],'notificationConflict':'company_'+letter} for letter in ('a','b')]}
        cls.config['verification'] += [{'database':'fixture_'+letter,'role':'tenant_'+letter,'positiveRead':['company_'+letter,'private_data'],'deniedRead':['company_'+letter,'restricted'],'deniedWrite':['company_'+letter,'restricted']} for letter in ('a','b')]
        cls.inventory=cls.root/'inventory.json'; cls.inventory.write_text(json.dumps(cls.config)); cls.inventory.chmod(0o600)
    @classmethod
    def tool_run(cls,args,input=None):
        no_output = Path(args[0]).stem == 'pg_ctl'
        r=subprocess.run(args,input=input,text=True,encoding='utf-8',env=cls.env,stdout=subprocess.DEVNULL if no_output else subprocess.PIPE,stderr=subprocess.DEVNULL if no_output else subprocess.PIPE,timeout=180 if Path(args[0]).stem in ('initdb','pg_ctl') else 60)
        if r.returncode:
            raise AssertionError(Path(args[0]).name+' failed: '+(r.stderr or 'owned fixture tool failed')[-1000:])
        return r.stdout
    @classmethod
    def sql(cls,database,sql):
        return cls.tool_run(['psql','-X','-q','-A','-t','-v','ON_ERROR_STOP=1','-d',database],sql)
    def test_actual_fleet_dump_download_isolated_restore_and_privileges(self):
        import isolated_restore
        import pg_backend
        real_command=pg_backend.command
        advanced=[]
        def advance_after_real_dump(args,deadline,env=None,input=None):
            result=real_command(args,deadline,env,input)
            if args[0]=='pg_dump' and '--format=custom' in args and args[args.index('-d')+1]=='fixture_a':
                self.sql('fixture_a',"SELECT nextval('company_a.private_data_id_seq')")
                advanced.append(True)
            return result
        with mock.patch.object(pg_backend,'command',side_effect=advance_after_real_dump):
            result=self.mod.capture(self.inventory)
        self.assertEqual(advanced,[True],'real nextval must run after the real archive captured sequence state')
        self.assertEqual(self.sql('fixture_a','SELECT last_value FROM company_a.private_data_id_seq').strip(),'3')
        self.assertEqual(result['status'],'CAPTURE_COMPLETE')
        role_proof=json.loads((self.root/'captures'/result['runId']/'roles.proof.json').read_text())
        self.assertEqual(sum(m['member']=='maintenance' and m['role'] in ('tenant_a','tenant_b') for m in role_proof['memberships']),2)
        delegated=next(m for m in role_proof['memberships'] if m['member']=='delegate_member')
        self.assertEqual(delegated,{'role':'tenant_b','member':'delegate_member','grantor':'z_delegate','admin_option':False,'inherit_option':False,'set_option':True})
        for letter in ('a','b'):
            manifest=json.loads((self.root/'captures'/result['runId']/'manifest.json').read_text())
            descriptor=next(d for d in manifest['databaseProofs'] if d['name']=='fixture_'+letter)
            proof=json.loads((self.root/'captures'/result['runId']/descriptor['proof']).read_text())
            self.assertEqual(descriptor['sequenceStateOrigin'],'ARCHIVE_SETVAL')
            self.assertEqual(proof['sequences'][0]['last_value'],2,'proof must match archive even after live nextval')
            table=next(t for t in proof['tables'] if t['name']=='private_data')
            self.assertEqual(table['rows'],2, 'raw multiline JSON must count as one row frame')
        self.assertFalse((self.root/'captures'/result['runId']/'RESTORE_VERIFIED').exists())
        receipt=isolated_restore.restore(self.inventory,result['runId'],self.root/'new-isolated-restore')
        self.assertEqual(receipt['status'],'RESTORE_VERIFIED')
        self.assertEqual(len(receipt['databases']),3)
        self.assertEqual(receipt['files']['referenceCount'],2)
        self.assertNotEqual(receipt['targetSystemIdentifier'],self.config['systemIdentifier'])
        self.assertTrue(all(c['deniedRead']=='PASSED' and c['deniedWrite']=='PASSED' for c in receipt['security']['checks']))
        self.assertEqual(sum(c['notificationConflict']=='PASSED' for c in receipt['security']['checks']),2)
        self.assertEqual({c['role'] for c in receipt['security']['checks']},{'maintenance','tenant_a','tenant_b'})
        self.assertFalse((self.root/'new-isolated-restore/cluster/postmaster.pid').exists())
        invalid=json.loads(json.dumps(self.config))
        invalid['verification'][0]['deniedRead'][1]='nonexistent_denial_target'
        invalid_path=self.root/'invalid-denial-check.json'
        invalid_path.write_text(json.dumps(invalid)); invalid_path.chmod(0o600)
        invalid_destination=self.root/'invalid-denial-restore'
        with self.assertRaisesRegex(self.mod.BackupError,'RELATION_MISSING'):
            isolated_restore.restore(invalid_path,result['runId'],invalid_destination)
        self.assertFalse((invalid_destination/'restore-receipt.json').exists())
        self.assertFalse((invalid_destination/'cluster').exists())

    def test_database_role_settings_use_stable_role_name_order(self):
        from pg_backend import DB_METADATA, Session
        with Session('fixture_a',self.env,time.monotonic()+30) as session:
            metadata=session.json(DB_METADATA)
        self.assertEqual(metadata['settings'],[
            {'role':'maintenance','settings':['statement_timeout=2345']},
            {'role':'tenant_a','settings':['statement_timeout=1234']}])

    def test_late_schema_admission_revokes_completion(self):
        import pg_backend
        original=pg_backend.Postgres.capture_database
        def capture_then_admit(pg,db,run):
            result=original(pg,db,run)
            if db['name']=='fixture_b':
                self.sql('fixture_a','CREATE SCHEMA late_synthetic_schema')
            return result
        try:
            with mock.patch.object(pg_backend.Postgres,'capture_database',capture_then_admit):
                with self.assertRaisesRegex(self.mod.BackupError,'INVENTORY_CHANGED'):
                    self.mod.capture(self.inventory)
            latest=max((p for p in (self.root/'captures').iterdir() if p.is_dir()),key=lambda p:p.stat().st_mtime)
            self.assertFalse((latest/'CAPTURE_COMPLETE').exists())
        finally:
            self.sql('fixture_a','DROP SCHEMA IF EXISTS late_synthetic_schema')
    def test_omitted_company_fails_before_complete_marker(self):
        config=dict(self.config); config['databases']=config['databases'][:-1]
        inv=self.root/'omitted.json'; inv.write_text(json.dumps(config)); inv.chmod(0o600)
        with self.assertRaisesRegex(self.mod.BackupError,'INVENTORY'):
            self.mod.capture(inv)
    def test_wrong_major_fails_before_dump(self):
        config=dict(self.config); config['postgresMajor']=16
        inv=self.root/'wrong-major.json'; inv.write_text(json.dumps(config)); inv.chmod(0o600)
        with self.assertRaisesRegex(self.mod.BackupError,'VERSION'):
            self.mod.capture(inv)


if __name__=='__main__':
    unittest.main()










