import test from 'node:test';
import assert from 'node:assert/strict';
import {applyLifecycleHealth} from './lifecycle-health.mjs';
test('only converted HTTP processes get liveness probes; readiness stays separate',()=>{
 const services={'kabipay-auth':{},'kabipay-subgraphs':{},organization:{},'shared-payroll':{},'shared-employee':{},'shared-gateway':{},'shared-maintenance':{},'inbox-worker':{}};
 applyLifecycleHealth(services,{employee:4013,payroll:4016});
 for(const name of ['kabipay-auth','kabipay-subgraphs','organization','shared-payroll','shared-employee']){
  assert.equal(services[name].healthcheck.test[0],'CMD');assert.equal(services[name].healthcheck.test[1],'kabipay-health');
 }
 assert.match(services['shared-gateway'].healthcheck.test[3],/\/livez/);
 assert.equal(services['shared-maintenance'].healthcheck,undefined);assert.equal(services['inbox-worker'].healthcheck,undefined);
 assert.equal(JSON.stringify(services).includes('/readyz'),false);
});
