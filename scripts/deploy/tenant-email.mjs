// Public routing metadata only. Credential/key bytes never enter the renderer.
const domains=['leave','expense','employee','attendance','payroll','tax','performance'];
const mount=(source,target)=>({type:'bind',source,target,read_only:true,bind:{create_host_path:false}});
export function applyTenantEmail(c,files,services){
  const notification=services['shared-notification'];
  notification.environment.KABIPAY_EMAIL_WORKER_ENABLED=String(c.emailRuntimeEnabled);
  if(!c.emailRuntimeEnabled)return;
  notification.environment.KABIPAY_EMAIL_KEYRING_FILE='/run/email/keyring.json';
  notification.environment.KABIPAY_EMAIL_ROUTES_FILE='/run/email/routes.json';
  notification.volumes.push(mount(`${c.appDir}/secrets/notification-email/keyring.json`,'/run/email/keyring.json'),
    mount(`${c.appDir}/config/email/routes.json`,'/run/email/routes.json'));
  const companies=[];
  for(const company of c.companies){
    const tls=`/run/companies/${company.id}/tls`,source=`source-${company.slug}`;
    const routes=domains.map((domain,index)=>({domain,origin:`https://${source}:${8460+index}`}));
    companies.push({tenant_id:company.id,recipient_origin:routes.find(route=>route.domain==='employee').origin,domains:routes});
    for(const {domain,origin}of routes){
      const routesAllowed=domain==='employee'?['/internal/email/eligibility','/internal/email/recipient']:['/internal/email/eligibility'];
      const port={leave:4014,expense:4019,employee:4013,attendance:4015,payroll:4016,tax:4017,performance:4021}[domain];
      files['caddy/shared-source.caddy']+=`${origin} {\n tls ${tls}/server.pem ${tls}/server.key\n${routesAllowed.map(route=>
        ` handle ${route} {\n request_body {\n max_size 16KiB\n }\n reverse_proxy shared-${domain}:${port} {\n header_up X-Organization-Company-Id ${company.id}\n }\n }\n`).join('')} respond 404\n}\n`;
    }
  }
  files['config/email/routes.json']=JSON.stringify({version:1,companies},null,2)+'\n';
  // Keep the new authority separate from the business command wildcard.
  files['caddy/organization-internal.caddy']=files['caddy/organization-internal.caddy'].replace(
    ' respond 404', ' handle /internal/email/organization-policy {\n request_body {\n max_size 16KiB\n }\n reverse_proxy organization:4031\n }\n respond 404');
}
