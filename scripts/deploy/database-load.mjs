// Cadences are public deployment controls, never an authorization cache.
export function databaseLoad(input){
 const defaults={dependencyProbeIntervalMs:30000,maintenanceDiscoveryIntervalMs:5000};
 const valid=input===undefined||(input!==null&&typeof input==='object'&&!Array.isArray(input)&&
  Object.keys(input).every(key=>Object.hasOwn(defaults,key))&&Object.entries(input).every(([key,value])=>
   Number.isSafeInteger(value)&&value>=250&&value<=(key==='dependencyProbeIntervalMs'?300000:5000)));
 if(!valid)throw Error('Invalid database load controls');
 return {...defaults,...input};
}

export function applyDatabaseLoad(services,input){
 const controls=databaseLoad(input);
 for(const service of Object.values(services))if(service.command?.[0]?.startsWith('kabipay-')){
  service.environment??={};
  service.environment.KABIPAY_DEPENDENCY_PROBE_INTERVAL_MS=String(controls.dependencyProbeIntervalMs);
 }
 services['shared-maintenance'].environment.KABIPAY_TENANT_MAINTENANCE_POLL_MS=
  String(controls.maintenanceDiscoveryIntervalMs);
}
