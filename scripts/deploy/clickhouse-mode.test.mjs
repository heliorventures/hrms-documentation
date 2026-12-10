import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {render} from './render.mjs';
import {validateStartup} from './startup-scope.mjs';
const fixture=JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url)));
test('paused mode retains exact inventory and stops only ClickHouse dependents in startup selection',()=>{
 const enabled=render(fixture),paused=render({...fixture,clickhouseMode:'paused'});
 const before=JSON.parse(enabled['compose.json']),after=JSON.parse(paused['compose.json']),r=JSON.parse(paused['release.json']);
 assert.equal(r.clickhouseMode,'paused');assert.deepEqual(Object.keys(after.services),Object.keys(before.services));
 const scope=validateStartup(r,after,paused['startup-services.txt'],JSON.parse(paused['compose-active.json']));
 for(const name of ['history-worker','reporting-worker','control-history-worker','archive','private-operator-audit','private-audit-history','private-delivery-history'])assert(!scope.active.includes(name),name);
 for(const name of ['inbox-worker','capture-coordinator','shared-source','shared-auth','shared-ui','organization'])assert(scope.active.includes(name),name);
 for(const name of scope.all.filter(n=>/^private-(audit|delivery)-/.test(n))){assert(!scope.active.includes(name));assert.deepEqual(after.services[name].profiles,before.services[name].profiles??['paused-clickhouse']);}
 assert.equal(after.services['shared-notification'].environment.KABIPAY_EMAIL_WORKER_ENABLED,'false');
 const tampered=structuredClone(after);delete tampered.services['history-worker'].profiles;assert.throws(()=>validateStartup(r,tampered,paused['startup-services.txt'],JSON.parse(paused['compose-active.json'])));
});
test('enabled default is explicit and invalid lifecycle modes fail closed',()=>{
 assert.equal(JSON.parse(render(fixture)['release.json']).clickhouseMode,'enabled');
 for(const clickhouseMode of [true,null,'disabled',''])assert.throws(()=>render({...fixture,clickhouseMode}),/ClickHouse mode/);
});
test('persistent pause fence blocks enabled releases through every unfinished transition',async()=>{
 const {validateLifecycleState}=await import('./startup-scope.mjs');
 for(const phase of ['pausing','workers-stopped','paused','server-starting','server-ready','resuming']){
  assert.throws(()=>validateLifecycleState({version:1,phase},'enabled'),/lifecycle/);
  assert.doesNotThrow(()=>validateLifecycleState({version:1,phase},'paused'));
 }
 assert.doesNotThrow(()=>validateLifecycleState(null,'enabled'));
 assert.doesNotThrow(()=>validateLifecycleState({version:1,phase:'enabled'},'enabled'));
 for(const state of [{phase:'enabled'},{version:1,phase:'unknown'},{}])assert.throws(()=>validateLifecycleState(state,'paused'));
});
