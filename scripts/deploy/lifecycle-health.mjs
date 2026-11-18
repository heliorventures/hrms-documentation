// Liveness controls process recovery. Dependency readiness is a separate signal.
export function applyLifecycleHealth(services, tenantServices) {
 const ports={'kabipay-auth':4001,'kabipay-subgraphs':4010,organization:4031,'shared-auth':4001,
  ...Object.fromEntries(Object.entries(tenantServices).map(([name,port])=>[`shared-${name}`,port]))};
 const timing={interval:'15s',timeout:'3s',retries:3,start_period:'10s'};
 for(const [name,port]of Object.entries(ports))if(services[name])services[name].healthcheck={test:['CMD','kabipay-health','--port',String(port)],...timing};
 for(const name of ['kabipay-gateway','shared-gateway'])if(services[name])services[name].healthcheck={
  test:['CMD','node','-e',"const h=require('node:http');const r=h.get('http://127.0.0.1:4009/livez',s=>{s.resume();process.exit(s.statusCode===200?0:1)});r.setTimeout(2000,()=>r.destroy());r.on('error',()=>process.exit(1));"],...timing};
}
