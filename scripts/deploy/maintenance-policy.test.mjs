import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {render} from './render.mjs';
const fixture=JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url)));

test('maintenance policy is a checksummed public artifact mounted only into its owning daemon',()=>{
 const policy={version:1,jobs:{attendance:{enabled:true,reconciliationCron:'*/5 * * * *'},surveys:{enabled:false}}};
 const files=render({...fixture,maintenancePolicy:policy});
 assert.deepEqual(JSON.parse(files['config/maintenance-policy.json']),policy);
 const services=JSON.parse(files['compose.json']).services;
 const readers=Object.entries(services).filter(([,s])=>s.volumes?.some(v=>v.target==='/run/maintenance/policy.json'));
 assert.deepEqual(readers.map(([n])=>n),['shared-maintenance']);
 const mount=readers[0][1].volumes.find(v=>v.target==='/run/maintenance/policy.json');
 assert.equal(mount.read_only,true);assert.equal(mount.bind.create_host_path,false);
 assert.equal(readers[0][1].environment.KABIPAY_MAINTENANCE_POLICY_FILE,mount.target);
 assert(files['release.sha256'].includes('  config/maintenance-policy.json\n'));
 assert.equal(services['shared-notification'].environment.KABIPAY_EMAIL_WORKER_ENABLED,'false');
 assert.deepEqual(JSON.parse(render(fixture)['config/maintenance-policy.json']),{version:1,jobs:{}});
});

test('maintenance manifest accepts only known typed jobs and a numeric cron grammar',()=>{
 for(const policy of [null,[],{version:2,jobs:{}},{version:1,jobs:{unknown:{enabled:true}}},
  {version:1,jobs:{attendance:{enabled:'true'}}},{version:1,jobs:{attendance:{enabled:true,command:'id'}}},
  {version:1,jobs:{attendance:{enabled:true,reconciliationCron:'* * * * *\n'}}}]){
  assert.throws(()=>render({...fixture,maintenancePolicy:policy}),/maintenance/i);
 }
});

test('policy-only release changes the maintenance service model while other processes stay unchanged',()=>{
 const before=JSON.parse(render(fixture)['compose.json']).services;
 const after=JSON.parse(render({...fixture,maintenancePolicy:{version:1,jobs:{attendance:{enabled:false}}}})['compose.json']).services;
 const label='io.kabipay.maintenance-policy-sha256';
 assert.match(before['shared-maintenance'].labels?.[label]??'',/^[a-f0-9]{64}$/);
 assert.notEqual(before['shared-maintenance'].labels[label],after['shared-maintenance'].labels[label]);
 for(const name of Object.keys(before).filter(n=>n!=='shared-maintenance'))assert.deepEqual(before[name],after[name],name);
 assert.deepEqual(before['shared-maintenance'].volumes,after['shared-maintenance'].volumes);
});
