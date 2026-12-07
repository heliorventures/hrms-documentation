// Declared pool maxima and a fresh, separately collected server observation.
// This tool never connects, tunes PostgreSQL or exports connection strings.
import {readFileSync,lstatSync,realpathSync} from 'node:fs';
import {fileURLToPath} from 'node:url';
import path from 'node:path';
const need=(ok,code='CONNECTION_BUDGET_INPUT_INVALID')=>{if(!ok)throw Error(code);};
const integer=(value,min=0,max=1000000)=>Number.isSafeInteger(value)&&value>=min&&value<=max;
const name=value=>typeof value==='string'&&/^[A-Za-z_][A-Za-z0-9_.:$-]{0,127}$/.test(value);
function shape(value,keys){need(value&&typeof value==='object'&&!Array.isArray(value)&&Object.keys(value).every(k=>keys.includes(k))&&keys.every(k=>Object.hasOwn(value,k)));}
function add(values){const result=values.reduce((a,b)=>a+b,0);need(Number.isSafeInteger(result));return result;}
function processInventory(values){
 need(Array.isArray(values)&&values.length>0&&values.length<=1000);const names=new Set();
 return values.map(row=>{
  shape(row,['name','replicas','pools']);need(name(row.name)&&!names.has(row.name)&&integer(row.replicas,1,100));names.add(row.name);
  need(Array.isArray(row.pools)&&row.pools.length>0&&row.pools.length<=101);const databases=new Set();
  const pools=row.pools.map(pool=>{shape(pool,['database','role','max']);need((name(pool.database)||pool.database==='*')&&name(pool.role)&&!databases.has(pool.database)&&integer(pool.max,1,10000));databases.add(pool.database);return {...pool};});
  return {name:row.name,replicas:row.replicas,pools,connections:add(pools.map(p=>p.max))*row.replicas};
 });
}
export function connectionBudget(plan,observation,{now=Date.now()}={}){
 shape(plan,['version','expectedSystemIdentifier','inventoryComplete','knownClientRoles','reserves','processes','replication']);
 need(plan.version===1&&plan.inventoryComplete===true&&typeof plan.expectedSystemIdentifier==='string'&&/^\d{1,30}$/.test(plan.expectedSystemIdentifier));
 need(Array.isArray(plan.knownClientRoles)&&plan.knownClientRoles.length>0&&plan.knownClientRoles.length<=1000&&plan.knownClientRoles.every(name)&&new Set(plan.knownClientRoles).size===plan.knownClientRoles.length);
 shape(plan.reserves,['administration','rollout','clients']);need(integer(plan.reserves.administration,1)&&integer(plan.reserves.rollout));
 need(Array.isArray(plan.reserves.clients)&&plan.reserves.clients.length>0&&plan.reserves.clients.length<=1000);
 for(const row of plan.reserves.clients){shape(row,['database','role','max']);need((name(row.database)||row.database==='*')&&name(row.role)&&integer(row.max,1,1000000));}
 need(add(plan.reserves.clients.map(row=>row.max))===plan.reserves.administration+plan.reserves.rollout,'CONNECTION_RESERVE_ALLOCATION_MISMATCH');
 shape(plan.replication,['senders','slots','reconnectSenders','temporarySlots']);need(Object.values(plan.replication).every(v=>integer(v)));
 shape(observation,['version','kind','systemIdentifier','observedAtUtc','server','clients']);
 need(observation.version===1&&observation.kind==='hrms_connection_observation'&&observation.systemIdentifier===plan.expectedSystemIdentifier,'CONNECTION_OBSERVATION_IDENTITY_MISMATCH');
 const observed=typeof observation.observedAtUtc==='string'&&/Z$/.test(observation.observedAtUtc)?Date.parse(observation.observedAtUtc):NaN;
 need(Number.isFinite(now)&&Number.isFinite(observed)&&now-observed<=900000&&observed-now<=5000,'CONNECTION_OBSERVATION_STALE_OR_FUTURE');
 shape(observation.server,['maxConnections','reservedConnections','superuserReservedConnections','maxWalSenders','maxReplicationSlots']);
 const server=observation.server;need(integer(server.maxConnections,1)&&Object.values(server).every(v=>integer(v))&&server.reservedConnections+server.superuserReservedConnections<server.maxConnections);
 need(Array.isArray(observation.clients)&&observation.clients.length<=1000);const unknown=new Set();let observedConnections=0;
 for(const row of observation.clients){shape(row,['database','role','connections']);need(name(row.database)&&name(row.role)&&integer(row.connections));observedConnections+=row.connections;if(!plan.knownClientRoles.includes(row.role))unknown.add(row.role);}
 const processes=processInventory(plan.processes),ordinaryConnections=add(processes.map(p=>p.connections));
 const allocations=new Map(),roleDatabases=new Map();
 for(const row of [...processes.flatMap(process=>process.pools.map(pool=>({...pool,max:pool.max*process.replicas}))),...plan.reserves.clients]){
  need(plan.knownClientRoles.includes(row.role),'CONNECTION_DECLARED_ROLE_NOT_KNOWN');
  const key=row.database+'\0'+row.role,prior=allocations.get(key);allocations.set(key,{database:row.database,role:row.role,max:(prior?.max??0)+row.max,observed:0});
  const databases=roleDatabases.get(row.role)??new Set();databases.add(row.database);roleDatabases.set(row.role,databases);
 }
 for(const databases of roleDatabases.values())need(!databases.has('*')||databases.size===1,'CONNECTION_AMBIGUOUS_ROLE_ALLOCATION');
 const undeclaredPairs=[];
 for(const row of observation.clients){const allocation=allocations.get(row.database+'\0'+row.role)??allocations.get('*\0'+row.role);if(allocation)allocation.observed+=row.connections;else undeclaredPairs.push({database:row.database,role:row.role});}
 const exceededAllocations=[...allocations.values()].filter(row=>row.observed>row.max);
 const requiredConnections=add([ordinaryConnections,plan.reserves.administration,plan.reserves.rollout]);
 const usableConnections=server.maxConnections-server.reservedConnections-server.superuserReservedConnections;
 const requiredWalSenders=add([plan.replication.senders,plan.replication.reconnectSenders]);
 const requiredReplicationSlots=add([plan.replication.slots,plan.replication.temporarySlots]);const violations=[];
 if(requiredConnections>usableConnections)violations.push('ORDINARY_CONNECTION_BUDGET_EXCEEDED');
 if(observedConnections>requiredConnections)violations.push('OBSERVED_CLIENTS_EXCEED_DECLARED_BUDGET');
 if(requiredWalSenders>server.maxWalSenders)violations.push('WAL_SENDER_BUDGET_EXCEEDED');
 if(requiredReplicationSlots>server.maxReplicationSlots)violations.push('REPLICATION_SLOT_BUDGET_EXCEEDED');
 if(unknown.size)violations.push('UNDECLARED_CLIENT_ROLE');
 if(undeclaredPairs.length)violations.push('UNDECLARED_DATABASE_ROLE');
 if(exceededAllocations.length)violations.push('OBSERVED_CALLER_ALLOCATION_EXCEEDED');
 return {version:1,kind:'hrms_connection_budget',systemIdentifier:observation.systemIdentifier,observedAtUtc:observation.observedAtUtc,
  ordinaryConnections,requiredConnections,usableConnections,remainingConnections:usableConnections-requiredConnections,
  requiredWalSenders,requiredReplicationSlots,observedConnections,unreviewedClientRoles:[...unknown].sort(),processes,
  fits:violations.length===0,violations,undeclaredPairs,exceededAllocations,notice:'Declared maxima and observed settings; lazy current sessions are not maxima. Database/role allocations aggregate shared credentials; they cannot distinguish processes using the same role. This does not establish RAM capacity.'};
}
const nodeLimits=new Map([['worker.mjs',4],['capture-worker.mjs',2],['archive-server.mjs',4]]);
const rustCommands=new Set(['auth','ops','organization','employee','leave','attendance','payroll','tax','benefits','expense','recruitment','performance','lms','succession','compensation','assets','grievance','workflow','notification','analytics','survey','tenant-maintenance'].map(name=>`kabipay-${name}`));
const noDatabaseScripts=new Set(['control-worker.mjs','private/worker.mjs','private/query-server.mjs','private/delivery-query-server.mjs']);
function script(service){return service.command?.[0]==='node'?service.command[1]?.replace(/^src\//,''):null;}
function isRust(service){return typeof service.command?.[0]==='string'&&service.command[0].startsWith('kabipay-');}
function pool(value){need(typeof value==='string'&&/^[1-9][0-9]{0,3}$/.test(value),'CONNECTION_RESOLVED_POOL_LIMIT_REQUIRED');return Number(value);}
export function pinPoolLimits(compose,{opsPerService,operatorMax=2,workerMax=4,captureMax=2}){
 need(integer(opsPerService,1,1000)&&integer(operatorMax,1,1000)&&integer(workerMax,1,16)&&integer(captureMax,1,16));
 for(const service of Object.values(compose.services)){
  if(isRust(service)){service.environment??={};service.environment.KABIPAY_DB_POOL_MAX=String(Object.hasOwn(service.environment,'KABIPAY_COMPANY_CONFIG_FILE')?opsPerService:operatorMax);}
  if(nodeLimits.has(script(service))){service.environment??={};service.environment.ORGANIZATION_METADATA_DB_POOL_MAX=String(script(service)==='capture-worker.mjs'?captureMax:workerMax);}
 }
}
function databaseBindings(bindings){
 shape(bindings,['metadata','companies']);need(name(bindings.metadata)&&Array.isArray(bindings.companies)&&bindings.companies.length>0&&bindings.companies.length<=100);
 const ids=new Set(),databases=new Set([bindings.metadata]);
 for(const company of bindings.companies){shape(company,['id','database']);need(typeof company.id==='string'&&/^[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}$/.test(company.id)&&name(company.database)&&!ids.has(company.id)&&!databases.has(company.database));ids.add(company.id);databases.add(company.database);}
 return bindings;
}
export function resolvedPoolInventory(compose,rawBindings){
 const bindings=databaseBindings(rawBindings);need(compose?.services&&typeof compose.services==='object');const result=[];
 for(const [serviceName,service] of Object.entries(compose.services)){
  const rust=isRust(service),node=nodeLimits.has(script(service));
  if(rust)need(rustCommands.has(service.command[0]),'CONNECTION_UNKNOWN_DATABASE_PROCESS');
  if(typeof service.image==='string'&&/(?:^|\/)kabipay-(?:svc|organization-events)(?=[:@])/.test(service.image))need(rust||node||noDatabaseScripts.has(script(service)),'CONNECTION_UNKNOWN_DATABASE_PROCESS');
  if(!rust&&!node)continue;
  need(service.entrypoint===undefined||service.entrypoint===null,'CONNECTION_UNKNOWN_DATABASE_PROCESS');
  need(name(serviceName)&&service.environment&&typeof service.environment==='object'&&!Array.isArray(service.environment),'CONNECTION_RESOLVED_ENVIRONMENT_REQUIRED');
  const env=service.environment;
  for(const key of Object.keys(env))if(/(?:POOL.*MAX|MAX.*POOL)/.test(key))need(['KABIPAY_DB_POOL_MAX','KABIPAY_TENANT_DB_POOL_MAX','ORGANIZATION_METADATA_DB_POOL_MAX'].includes(key),'CONNECTION_UNKNOWN_POOL_OVERRIDE');
  const replicas=service.deploy?.replicas??service.scale??1;need(integer(replicas,1,100)&&(!Object.hasOwn(service,'scale')||service.scale===replicas),'CONNECTION_REPLICA_COUNT_INVALID');
  const pools=[{database:bindings.metadata,max:pool(env[rust?'KABIPAY_DB_POOL_MAX':'ORGANIZATION_METADATA_DB_POOL_MAX'])}];
  if(rust&&Object.hasOwn(env,'KABIPAY_COMPANY_CONFIG_FILE')){const max=pool(env.KABIPAY_TENANT_DB_POOL_MAX);need(env.KABIPAY_TENANT_DB_CONNECTION_BUDGET===String(max*bindings.companies.length),'CONNECTION_COMPANY_POOL_BUDGET_MISMATCH');for(const company of bindings.companies)pools.push({database:company.database,max});}
  result.push({name:serviceName,replicas,pools});
 }
 return result.sort((a,b)=>a.name.localeCompare(b.name));
}
export function applicationRequirements(compose,companies){
 const bindings={metadata:'metadata',companies:companies.map(({id})=>({id,database:`company:${id}`}))};
 return {version:1,status:'HOST_BUDGET_UNVERIFIED',companyIds:companies.map(c=>c.id).sort(),expectedObservationMaxAgeSeconds:900,processes:resolvedPoolInventory(compose,bindings)};
}
function readJson(file){const info=lstatSync(file);need(info.isFile()&&!info.isSymbolicLink()&&info.size<=4*1024*1024,'CONNECTION_CONFIG_NOT_REGULAR');need(path.resolve(realpathSync(file))===path.resolve(file),'CONNECTION_CONFIG_PATH_ALIAS');if(process.platform!=='win32')need((info.mode&0o022)===0,'CONNECTION_CONFIG_WRITABLE');return JSON.parse(readFileSync(file,'utf8').replace(/^\uFEFF/,''));}
function canonicalProcess(process){return JSON.stringify({name:process.name,replicas:process.replicas,pools:process.pools.map(({database,max})=>({database,max})).toSorted((a,b)=>a.database.localeCompare(b.database))});}
export function checkRelease(directory,{now=Date.now()}={}){
 const compose=readJson(path.join(directory,'compose-active.json')),requirements=readJson(path.join(directory,'connection-requirements.json'));
 const config=readJson(path.join(directory,'operations/capacity/connection-budget.json')),observation=readJson(path.join(directory,'operations/capacity/connection-observation.json'));
 shape(config,['version','bindings','plan']);need(config.version===1);const bindings=databaseBindings(config.bindings);
 need(JSON.stringify(bindings.companies.map(c=>c.id).sort())===JSON.stringify(requirements.companyIds),'CONNECTION_COMPANY_INVENTORY_CHANGED');
 const expected=resolvedPoolInventory(compose,bindings),processes=processInventory(config.plan.processes);
 const verifier=expected.find(p=>p.name==='shared-maintenance');need(verifier&&config.plan.reserves.rollout>=add(verifier.pools.map(p=>p.max)),'CONNECTION_MAINTENANCE_PREFLIGHT_RESERVE_REQUIRED');
 for(const process of expected){const actual=processes.find(p=>p.name===process.name);need(actual&&canonicalProcess(process)===canonicalProcess(actual),'CONNECTION_RELEASE_PROCESS_BUDGET_MISMATCH');}
 const verifierPools=processes.find(p=>p.name==='shared-maintenance').pools;
 const reserveClients=config.plan.reserves.clients;need(Array.isArray(reserveClients),'CONNECTION_RESERVE_ALLOCATION_MISMATCH');
 for(const role of new Set(verifierPools.map(pool=>pool.role))){
  const pools=verifierPools.filter(pool=>pool.role===role),wildcard=add(reserveClients.filter(row=>row.role===role&&row.database==='*').map(row=>row.max));
  if(wildcard)need(wildcard>=add(pools.map(pool=>pool.max)),'CONNECTION_MAINTENANCE_PREFLIGHT_ROLE_RESERVE_REQUIRED');
  else for(const pool of pools)need(add(reserveClients.filter(row=>row.role===role&&row.database===pool.database).map(row=>row.max))>=pool.max,'CONNECTION_MAINTENANCE_PREFLIGHT_ROLE_RESERVE_REQUIRED');
 }
 const generated=applicationRequirements(compose,bindings.companies);need(JSON.stringify(generated)===JSON.stringify(requirements),'CONNECTION_RELEASE_REQUIREMENTS_CHANGED');
 return connectionBudget(config.plan,observation,{now});
}
export function budgetTemplate(directory){
 const compose=readJson(path.join(directory,'compose-active.json')),release=readJson(path.join(directory,'release.json'));
 need(Array.isArray(release.companyBindings)&&release.companyBindings.length>0);
 const bindings={metadata:'REPLACE_metadata_database',companies:release.companyBindings.map(c=>({id:c.id,database:`company_${c.slug.replaceAll('-','_')}`}))};
 const processes=resolvedPoolInventory(compose,bindings).map(process=>({...process,pools:process.pools.map(pool=>({...pool,role:'REPLACE_'+process.name.replaceAll('-','_')}))})),verifier=processes.find(p=>p.name==='shared-maintenance');
 processes.push({name:'monitor',replicas:1,pools:[{database:bindings.metadata,role:'REPLACE_monitor',max:1}]},{name:'sequential-backup',replicas:1,pools:[{database:'*',role:'REPLACE_backup',max:2}]});
 const clients=[{database:'*',role:'REPLACE_administration',max:5},...verifier.pools];
 return {version:1,bindings,plan:{version:1,expectedSystemIdentifier:'REPLACE_WITH_OBSERVED_SYSTEM_ID',inventoryComplete:false,knownClientRoles:[],reserves:{administration:5,rollout:add(verifier.pools.map(p=>p.max)),clients},processes,replication:{senders:0,slots:0,reconnectSenders:0,temporarySlots:0}}};
}
if(process.argv[1]&&path.resolve(process.argv[1])===fileURLToPath(import.meta.url)){
 try{let result;if(process.argv.length===4&&process.argv[2]==='--template'){console.log(JSON.stringify(budgetTemplate(process.argv[3]),null,2));process.exitCode=0;}
  else{if(process.argv.length===4&&process.argv[2]==='--check-release')result=checkRelease(process.argv[3]);
  else{need(process.argv.length===6&&process.argv[2]==='--config'&&process.argv[4]==='--observation','CONNECTION_BUDGET_USAGE');result=connectionBudget(readJson(process.argv[3]),readJson(process.argv[5]));}
  console.log(JSON.stringify(result,null,2));if(!result.fits)process.exitCode=2;}
 }catch(error){console.error(/^CONNECTION_[A-Z_]+$/.test(error.message)?error.message:'CONNECTION_BUDGET_CHECK_FAILED');process.exitCode=1;}
}
