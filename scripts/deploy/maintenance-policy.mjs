// Public control values only. The daemon verifies calendar semantics before DB I/O.
import {createHash} from 'node:crypto';
const names=new Set(['offboarding','attendance','surveys','celebrations','performance_cycles',
 'performance_deadlines','company_upload_expiry','video_upload_expiry','private_file_cleanup']);
const need=ok=>{if(!ok)throw Error('Invalid maintenance policy');};
const object=v=>v!==null&&typeof v==='object'&&!Array.isArray(v);
export function maintenancePolicy(input){
 const policy=input===undefined?{version:1,jobs:{}}:input;
 need(object(policy)&&Object.keys(policy).length===2&&policy.version===1&&object(policy.jobs));
 need(Object.keys(policy.jobs).every(name=>names.has(name)));
 for(const rule of Object.values(policy.jobs)){
  need(object(rule)&&Object.hasOwn(rule,'enabled')&&typeof rule.enabled==='boolean'&&
   Object.keys(rule).every(key=>['enabled','reconciliationCron'].includes(key)));
  if(Object.hasOwn(rule,'reconciliationCron'))need(typeof rule.reconciliationCron==='string'&&
   rule.reconciliationCron.length<=256&&/^[0-9*/,\-]+(?: [0-9*/,\-]+){4}$/.test(rule.reconciliationCron));
 }
 return policy;
}
export function applyMaintenancePolicy(config,files,services){
 const policy=maintenancePolicy(config.maintenancePolicy),target='/run/maintenance/policy.json';
 files['config/maintenance-policy.json']=JSON.stringify(policy,null,2)+'\n';
 const service=services['shared-maintenance'];need(service&&service.environment&&service.volumes);
 service.labels={...service.labels,'io.kabipay.maintenance-policy-sha256':
  createHash('sha256').update(files['config/maintenance-policy.json']).digest('hex')};
 service.environment.KABIPAY_MAINTENANCE_POLICY_FILE=target;
 service.volumes.push({type:'bind',source:`${config.appDir}/config/maintenance-policy.json`,target,
  read_only:true,bind:{create_host_path:false}});
}
