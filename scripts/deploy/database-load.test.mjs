import test from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {render} from './render.mjs';

const fixture=()=>JSON.parse(readFileSync(new URL('../../deploy/hrms/manifest.example.json',import.meta.url)));
const model=config=>JSON.parse(render(config)['compose.json']);

test('database load defaults pin slower probes on Rust processes and discovery only on maintenance',()=>{
 const config=fixture();delete config.databaseLoad;
 const services=model(config).services;
 for(const service of Object.values(services))if(service.command?.[0]?.startsWith('kabipay-')){
  assert.equal(service.environment.KABIPAY_DEPENDENCY_PROBE_INTERVAL_MS,'30000');
 }
 assert.equal(services['shared-maintenance'].environment.KABIPAY_TENANT_MAINTENANCE_POLL_MS,'5000');
 for(const [name,service]of Object.entries(services))if(name!=='shared-maintenance')assert.equal(service.environment?.KABIPAY_TENANT_MAINTENANCE_POLL_MS,undefined);
 assert.equal(services['shared-employee'].healthcheck.interval,'15s');
 assert.equal(services['shared-employee'].environment.KABIPAY_DB_POOL_MAX,'1');
 assert.equal(config.emailRuntimeEnabled,false);
});

test('bounded operator cadence overrides are included in Compose without changing pool requirements',()=>{
 const config=fixture(),baseline=render(config)['connection-requirements.json'];
 config.databaseLoad={dependencyProbeIntervalMs:60000,maintenanceDiscoveryIntervalMs:2500};
 const files=render(config),services=JSON.parse(files['compose.json']).services;
 assert.equal(services.organization.environment.KABIPAY_DEPENDENCY_PROBE_INTERVAL_MS,'60000');
 assert.equal(services['shared-maintenance'].environment.KABIPAY_TENANT_MAINTENANCE_POLL_MS,'2500');
 assert.equal(files['connection-requirements.json'],baseline);
});

test('invalid or misspelled database load controls fail before rendering',()=>{
 for(const value of [null,[],false,{unknown:1},{dependencyProbeIntervalMs:'30000'},
  {dependencyProbeIntervalMs:249},{dependencyProbeIntervalMs:300001},{dependencyProbeIntervalMs:NaN},
  {maintenanceDiscoveryIntervalMs:249},{maintenanceDiscoveryIntervalMs:5001},{maintenanceDiscoveryIntervalMs:1.5}]){
  const config=fixture();config.databaseLoad=value;assert.throws(()=>render(config),/Invalid database load controls/);
 }
 for(const value of [{},{dependencyProbeIntervalMs:250},{dependencyProbeIntervalMs:300000},
  {maintenanceDiscoveryIntervalMs:250},{maintenanceDiscoveryIntervalMs:5000}]){
  const config=fixture();config.databaseLoad=value;assert.doesNotThrow(()=>render(config));
 }
});
