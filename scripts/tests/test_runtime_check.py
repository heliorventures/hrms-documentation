"""One-shot monitoring semantics; no production connections or messages."""
import importlib.util,json,unittest,sys
from pathlib import Path
from unittest.mock import patch
HERE=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(HERE/'operations'))
class RuntimeCheckTests(unittest.TestCase):
    def load(self):
        spec=importlib.util.spec_from_file_location('runtime_check',HERE/'operations/check_runtime.py')
        module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module);return module
    def test_external_reports_fixed_statuses_without_exporting_body(self):
        m=self.load();config=dict(version=1,timeoutSeconds=3,checks=[dict(name='company-lookup',url='https://hrms.example.com/auth/client/tenants/example',expectedStatus=200)])
        with patch.object(m,'get_status',return_value=502):result=m.check_external(config)
        self.assertEqual(result['status'],'unavailable');self.assertEqual(result['checks'][0]['status'],502)
        with patch.object(m,'get_status',return_value=200):self.assertEqual(m.check_external(config)['status'],'healthy')
    def test_external_rejects_credentials_queries_redirects_and_plain_http_configuration(self):
        m=self.load()
        for url in ['http://hrms.example.com','https://user:private@hrms.example.com','https://hrms.example.com?token=private','https://hrms.example.com/#private']:
            with self.assertRaises(ValueError):m.check_external(dict(version=1,timeoutSeconds=3,checks=[dict(name='bad',url=url,expectedStatus=200)]))
    def test_host_failure_never_starts_or_changes_a_container(self):
        m=self.load();commands=[]
        def command(args,*unused,**kwargs):commands.append(args);return json.dumps([dict(Id='a'*64,State=dict(Running=False,Status='exited'),HostConfig=dict(RestartPolicy=dict(Name='unless-stopped')))])
        config=dict(version=1,timeoutSeconds=3,container='postgres',expectedSystemId='12345',expectedDatabases=['metadata'])
        with patch.object(m,'command',side_effect=command):result=m.check_host(config)
        self.assertEqual(result['status'],'unavailable');self.assertEqual(len(commands),1);self.assertEqual(commands[0][:4],['docker','--host','unix:///var/run/docker.sock','inspect'])
        self.assertNotIn('Env',json.dumps(result))
    def test_host_readiness_checks_exact_cluster_and_database_names(self):
        m=self.load();config=dict(version=1,timeoutSeconds=3,container='postgres',expectedSystemId='12345',expectedDatabases=['metadata'])
        state=json.dumps([dict(Id='a'*64,State=dict(Running=True,Status='running'),HostConfig=dict(RestartPolicy=dict(Name='unless-stopped')))])
        with patch.object(m,'command',side_effect=[state,json.dumps(dict(systemId='99999',databases=['metadata']))]):self.assertEqual(m.check_host(config)['status'],'unavailable')
        with patch.object(m,'command',side_effect=[state,json.dumps(dict(systemId='12345',databases=['metadata']))]):self.assertEqual(m.check_host(config)['status'],'healthy')
    def test_external_mode_requires_a_fresh_remote_host_heartbeat_when_configured(self):
        import monitor_state
        m=self.load();config=dict(version=1,timeoutSeconds=3,heartbeatFile='/protected/host-state.json',
            heartbeatMaxAgeSeconds=180,checks=[dict(name='health',url='https://hrms.example.com/healthz',expectedStatus=200)])
        with patch.object(m,'get_status',return_value=200),patch.object(monitor_state,'read_protected',return_value=b'{"lastCompletedAt":1000}'),patch('time.time',return_value=1200):
            result=m.check_external(config)
        self.assertEqual(result['status'],'unavailable');self.assertEqual(result['hostHeartbeat']['code'],'MONITOR_RUN_MISSING')
    def test_infrastructure_cli_configuration_failure_is_versioned_unknown_and_nonzero(self):
        m=self.load()
        from io import StringIO
        output=StringIO()
        with patch.object(sys,'argv',['check_runtime.py','--mode','infrastructure','--config','/missing']),patch('sys.stdout',output):
            code=m.main()
        self.assertNotEqual(code,0)
        result=json.loads(output.getvalue())
        self.assertEqual(result.get('version'),1);self.assertEqual(result['status'],'unknown')
if __name__=='__main__':unittest.main()
