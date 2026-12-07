import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync,mkdirSync,writeFileSync,mkdtempSync,rmSync} from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import {render} from './render.mjs';

const module=await import('./connection-budget.mjs').catch(error=>{if(error.code!=='ERR_MODULE_NOT_FOUND')throw error;return {};});
const now=Date.parse('2026-11-27T04:00:00Z');
function observation(){return {version:1,kind:'hrms_connection_observation',systemIdentifier:'1234567890',observedAtUtc:new Date(now-1000).toISOString(),server:{maxConnections:200,reservedConnections:0,superuserReservedConnections:3,maxWalSenders:10,maxReplicationSlots:10},clients:[{database:'metadata',role:'operator',connections:1}]};}
function plan(companies=5){const value={version:1,expectedSystemIdentifier:'1234567890',inventoryComplete:true,knownClientRoles:['operator','application'],reserves:{administration:5,rollout:5,clients:[{database:'*',role:'operator',max:10}]},processes:[
 {name:'shared-applications',replicas:20,pools:[{database:'metadata',max:1},...Array.from({length:companies},(_,i)=>({database:`company_${i+1}`,max:1}))]},
 {name:'operator-applications',replicas:3,pools:[{database:'metadata',max:1}]},
 {name:'projection-workers',replicas:3,pools:[{database:'metadata',max:4}]},
 {name:'archive',replicas:1,pools:[{database:'metadata',max:4}]},
 {name:'capture',replicas:1,pools:[{database:'metadata',max:2}]},
 {name:'cdc-sql',replicas:4,pools:[{database:'metadata',max:2}]},
 {name:'monitor',replicas:1,pools:[{database:'metadata',max:1}]},
 {name:'backups',replicas:1,pools:[{database:'metadata',max:2}]},
 {name:'finance-and-rms',replicas:1,pools:[{database:'metadata',max:15}]}
 ],replication:{senders:4,slots:4,reconnectSenders:2,temporarySlots:1}};value.processes=protectedProcesses(value.processes);return value;}
function protectedProcesses(rows){return rows.map(process=>({...process,pools:process.pools.map(pool=>({...pool,role:'application'}))}));}
function evaluate(p=plan(),o=observation()){assert.equal(typeof module.connectionBudget,'function','whole-host connection admission is not implemented');return module.connectionBudget(p,o,{now});}

test('whole-host budget includes shared, Node, CDC SQL, other applications and recovery reserves',()=>{
 const result=evaluate();assert.equal(result.ordinaryConnections,167);assert.equal(result.requiredConnections,177);assert.equal(result.usableConnections,197);assert.equal(result.fits,true);assert.equal(result.requiredWalSenders,6);assert.equal(result.requiredReplicationSlots,5);
});
test('3/5/10 companies and replicas have separate observable admission outcomes',()=>{
 assert(evaluate(plan(3)).fits);assert(evaluate(plan(5)).fits);const result=evaluate(plan(10));assert(!result.fits);assert(result.violations.includes('ORDINARY_CONNECTION_BUDGET_EXCEEDED'));
 const p=plan(5);p.processes[0].replicas=40;assert(!evaluate(p).fits);
});
test('sender and slot limits fail independently of ordinary pools',()=>{
 const o=observation();o.server.maxWalSenders=5;o.server.maxReplicationSlots=4;const result=evaluate(plan(),o);assert(!result.fits);assert.deepEqual(result.violations.sort(),['REPLICATION_SLOT_BUDGET_EXCEEDED','WAL_SENDER_BUDGET_EXCEEDED']);
});
test('observed clients exceeding the declared maxima invalidate an otherwise fitting plan',()=>{
 const o=observation();o.clients[0].connections=178;const result=evaluate(plan(),o);assert.equal(result.fits,false);assert(result.violations.includes('OBSERVED_CLIENTS_EXCEED_DECLARED_BUDGET'));
});
test('known RMS role cannot borrow idle application allocations or an undeclared database',()=>{
 const p=plan(),o=observation();p.knownClientRoles.push('rms');
 p.processes=p.processes.map(process=>({...process,pools:process.pools.map(pool=>({...pool,role:'application'}))}));
 p.processes.push({name:'rms',replicas:1,pools:[{database:'rms',role:'rms',max:2}]});
 p.reserves.clients=[{database:'*',role:'operator',max:10}];
 o.clients.push({database:'rms',role:'rms',connections:80});
 assert(evaluate(p,o).violations.includes('OBSERVED_CALLER_ALLOCATION_EXCEEDED'));
 o.clients[1]={database:'undeclared',role:'rms',connections:1};
 assert(evaluate(p,o).violations.includes('UNDECLARED_DATABASE_ROLE'));
});
test('role-wide allocations share one cap across databases and cannot overlap exact allocations',()=>{
 const p=plan(),o=observation();o.clients=[{database:'metadata',role:'operator',connections:6},{database:'company_1',role:'operator',connections:5}];
 assert(evaluate(p,o).violations.includes('OBSERVED_CALLER_ALLOCATION_EXCEEDED'));
 p.reserves.clients=[{database:'*',role:'operator',max:9},{database:'metadata',role:'operator',max:1}];
 assert.throws(()=>evaluate(p,o),/CONNECTION_AMBIGUOUS_ROLE_ALLOCATION/);
 p.reserves.clients=[{database:'*',role:'operator',max:9}];assert.throws(()=>evaluate(p,o),/CONNECTION_RESERVE_ALLOCATION_MISMATCH/);
});
test('unknown callers, incomplete inventory, stale/future/wrong-cluster observations never certify capacity',()=>{
 const o=observation();o.clients[0].role='unreviewed';assert(evaluate(plan(),o).violations.includes('UNDECLARED_CLIENT_ROLE'));
 for(const mutate of [p=>{p.inventoryComplete=false;},p=>{p.processes.push(structuredClone(p.processes[0]));},p=>{p.processes[0].replicas=1.2;},p=>{p.processes[0].pools[0].max=0;},p=>{p.secret='NEVER_EXPORT';}]){const p=plan();mutate(p);assert.throws(()=>evaluate(p),/CONNECTION_/);}
 for(const mutate of [o=>{o.systemIdentifier='999';},o=>{o.observedAtUtc=new Date(now-901000).toISOString();},o=>{o.observedAtUtc=new Date(now+6000).toISOString();},o=>{delete o.server.reservedConnections;}]){const o=observation();mutate(o);assert.throws(()=>evaluate(plan(),o),/CONNECTION_/);}
});
test('resolved application inventory counts every rendered PG process and preserves separate companies',()=>{
 assert.equal(typeof module.resolvedPoolInventory,'function');const fixture=JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url)));const files=render(fixture);const compose=JSON.parse(files['compose-active.json']);
 const bindings={metadata:'metadata',companies:fixture.companies.map((c,i)=>({id:c.id,database:`company_${i+1}`}))};
 const processes=module.resolvedPoolInventory(compose,bindings);assert.equal(processes.length,28);assert.equal(processes.find(p=>p.name==='shared-auth').pools.length,3);assert.equal(processes.find(p=>p.name==='kabipay-auth').pools[0].max,2);assert.equal(processes.find(p=>p.name==='capture-coordinator').pools[0].max,2);assert.equal(processes.find(p=>p.name==='archive').pools[0].max,4);
 compose.services['shared-auth'].deploy={replicas:2};assert.equal(module.resolvedPoolInventory(compose,bindings).find(p=>p.name==='shared-auth').replicas,2);
 compose.services['shared-auth'].environment.KABIPAY_AUTH_DB_POOL_MAX='99';assert.throws(()=>module.resolvedPoolInventory(compose,bindings),/CONNECTION_/);
});
test('rendered release declares its application connection requirements without claiming host certification',()=>{
 const fixture=JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url)));const files=render(fixture);assert(files['connection-requirements.json'],'release omits non-shared database callers');const requirements=JSON.parse(files['connection-requirements.json']);assert.equal(requirements.status,'HOST_BUDGET_UNVERIFIED');assert.equal(requirements.processes.length,28);assert.equal(requirements.companyIds.length,2);assert.equal(requirements.expectedObservationMaxAgeSeconds,900);
});

test('operator template preserves every rendered caller but cannot certify an incomplete host inventory',()=>{
 const fixture=JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url))),files=render(fixture),root=mkdtempSync(path.join(os.tmpdir(),'hrms-capacity-template-'));
 try{
  for(const file of ['compose-active.json','release.json'])writeFileSync(path.join(root,file),files[file],{mode:0o600});
  const template=module.budgetTemplate(root);assert.equal(template.plan.inventoryComplete,false);assert.equal(template.plan.processes.length,30);assert.equal(template.bindings.companies.length,fixture.companies.length);assert.equal(template.plan.reserves.rollout,3);assert.throws(()=>evaluate(template.plan),/CONNECTION_/);
 }finally{assert.equal(path.dirname(root),os.tmpdir());assert.match(path.basename(root),/^hrms-capacity-template-/);rmSync(root,{recursive:true,force:true});}
});
test('unrecognized database-capable executables and inherited pool knobs cannot escape the inventory',()=>{
 assert.equal(typeof module.resolvedPoolInventory,'function');const bindings={metadata:'metadata',companies:[{id:'11111111-1111-4111-8111-111111111111',database:'company_one'}]};
 for(const service of [{image:'kabipay-organization-events:tag',command:['node','src/new-db-worker.mjs'],networks:['metadata'],environment:{ORGANIZATION_METADATA_DB_POOL_MAX:'8'}},{image:'kabipay-svc:tag',command:['kabipay-unreviewed'],environment:{KABIPAY_DB_POOL_MAX:'8'}}])assert.throws(()=>module.resolvedPoolInventory({services:{new_worker:service}},bindings),/CONNECTION_UNKNOWN_DATABASE_PROCESS/);
});
test('release admission binds actual application maxima and exact company scope to a fresh whole-host plan',()=>{
 const fixture=JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url))),files=render(fixture);const root=mkdtempSync(path.join(os.tmpdir(),'hrms-capacity-'));
 try{
  mkdirSync(path.join(root,'operations/capacity'),{recursive:true,mode:0o700});for(const file of ['compose-active.json','connection-requirements.json'])writeFileSync(path.join(root,file),files[file],{mode:0o600});
  const bindings={metadata:'metadata',companies:fixture.companies.map((c,i)=>({id:c.id,database:`company_${i+1}`}))};const p=plan(2);p.processes=protectedProcesses(module.resolvedPoolInventory(JSON.parse(files['compose-active.json']),bindings));p.processes.push({name:'monitor-backup-and-external',replicas:1,pools:[{database:'metadata',role:'application',max:20}]});
  p.reserves.clients=[{database:'*',role:'operator',max:5},...p.processes.find(process=>process.name==='shared-maintenance').pools,{database:'metadata',role:'application',max:2}];
  const save=()=>{writeFileSync(path.join(root,'operations/capacity/connection-budget.json'),JSON.stringify({version:1,bindings,plan:p}),{mode:0o600});writeFileSync(path.join(root,'operations/capacity/connection-observation.json'),JSON.stringify(observation()),{mode:0o600});};
  save();assert(module.checkRelease(root,{now}).fits);
  const reserved=structuredClone(p.reserves.clients);p.reserves.clients=[{database:'*',role:'operator',max:10}];save();assert.throws(()=>module.checkRelease(root,{now}),/CONNECTION_MAINTENANCE_PREFLIGHT_ROLE_RESERVE_REQUIRED/);p.reserves.clients=reserved;
  p.processes.find(p=>p.name==='shared-payroll').pools[0].max=2;save();assert.throws(()=>module.checkRelease(root,{now}),/CONNECTION_RELEASE_PROCESS_BUDGET_MISMATCH/);
  p.processes=protectedProcesses(module.resolvedPoolInventory(JSON.parse(files['compose-active.json']),bindings));bindings.companies.pop();save();assert.throws(()=>module.checkRelease(root,{now}),/CONNECTION_COMPANY_INVENTORY_CHANGED/);
 }finally{assert.equal(path.dirname(root),os.tmpdir());assert.match(path.basename(root),/^hrms-capacity-/);rmSync(root,{recursive:true,force:true});}
});
