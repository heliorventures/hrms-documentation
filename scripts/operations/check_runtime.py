"""One-shot availability checks. Reports metadata only; never restarts anything."""
import argparse,datetime,json,re,subprocess,sys,urllib.error,urllib.parse,urllib.request
DOCKER=['docker','--host','unix:///var/run/docker.sock']

def require(ok):
    if not ok:raise ValueError('INVALID_MONITOR_CONFIGURATION')

def validate(config,fields):
    require(isinstance(config,dict)and set(config)<=set(fields)|{'version','timeoutSeconds','maintenanceUntilUtc'})
    require(type(config.get('version'))is int and config['version']==1)
    timeout=config.get('timeoutSeconds');require(type(timeout)is int and 1<=timeout<=30)
    return timeout

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*_):return None

def get_status(url,timeout):
    opener=urllib.request.build_opener(NoRedirect())
    try:
        with opener.open(urllib.request.Request(url,headers={'Accept':'application/json','User-Agent':'HRMS-availability/1.0'}),timeout=timeout)as response:
            return response.status
    except urllib.error.HTTPError as error:return error.code
    except (urllib.error.URLError,TimeoutError,OSError):return None

def check_external(config):
    timeout=validate(config,{'checks','heartbeatFile','heartbeatMaxAgeSeconds'});checks=config.get('checks');require(isinstance(checks,list)and 1<=len(checks)<=32)
    seen=set();prepared=[]
    for row in checks:
        require(isinstance(row,dict)and set(row)=={'name','url','expectedStatus'})
        name=row['name'];require(isinstance(name,str)and re.fullmatch('[a-z][a-z0-9_-]{0,63}',name)and name not in seen);seen.add(name)
        require(isinstance(row['url'],str));url=urllib.parse.urlsplit(row['url'])
        require(url.scheme=='https'and url.hostname and not url.username and not url.password and not url.query and not url.fragment)
        require(type(row['expectedStatus'])is int and 200<=row['expectedStatus']<=299);prepared.append(row)
    results=[dict(name=row['name'],status=get_status(row['url'],timeout),expectedStatus=row['expectedStatus'])for row in prepared]
    result=dict(status='healthy'if all(row['status']==row['expectedStatus']for row in results)else'unavailable',checks=results)
    if 'heartbeatFile'in config:
        from monitor_state import read_protected,heartbeat
        import time
        maximum=config.get('heartbeatMaxAgeSeconds',180);require(type(maximum)is int and 60<=maximum<=3600)
        try:observed=heartbeat(json.loads(read_protected(config['heartbeatFile'])),time.time(),maximum)
        except Exception:observed=dict(healthy=False,code='MONITOR_RUN_MISSING')
        result['hostHeartbeat']=observed
        if not observed['healthy']:result['status']='unavailable'
    return result

def command(args,timeout,input=None):
    result=subprocess.run(args,input=input,text=True,capture_output=True,timeout=timeout)
    if result.returncode or len(result.stdout)+len(result.stderr)>2_000_000:raise RuntimeError('MONITOR_COMMAND_FAILED')
    return result.stdout

def check_host(config):
    timeout=validate(config,{'container','expectedSystemId','expectedDatabases'})
    name=config.get('container');require(isinstance(name,str)and re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}',name))
    system=config.get('expectedSystemId');require(isinstance(system,str)and re.fullmatch('[0-9]{1,30}',system))
    databases=config.get('expectedDatabases');require(isinstance(databases,list)and 1<=len(databases)<=100 and len(set(databases))==len(databases))
    require(all(isinstance(name,str)and re.fullmatch('[a-z][a-z0-9_]{0,62}',name)for name in databases))
    rows=json.loads(command([*DOCKER,'inspect',name],timeout));require(isinstance(rows,list)and len(rows)==1)
    row=rows[0];state=row['State'];result=dict(status='unavailable',containerId=row['Id'],running=state['Running'],restartPolicy=row['HostConfig']['RestartPolicy']['Name'])
    if not state['Running']or state['Status']!='running':return result
    names=','.join("'"+name+"'"for name in databases)
    sql="BEGIN READ ONLY; SET LOCAL statement_timeout='5s'; SELECT jsonb_build_object('systemId',(SELECT system_identifier::text FROM pg_control_system()),'databases',(SELECT coalesce(jsonb_agg(datname ORDER BY datname),'[]')FROM pg_database WHERE datallowconn AND datname IN("+names+"))); COMMIT;"
    args=[*DOCKER,'exec','-i',name,'sh','-c','exec psql -X --no-password -qAt -v ON_ERROR_STOP=1 -P pager=off -U "${POSTGRES_USER:-postgres}" -d postgres']
    actual=json.loads(command(args,timeout,input=sql))
    result.update(clusterMatches=actual.get('systemId')==system,databasesMatch=actual.get('databases')==sorted(databases))
    if result['clusterMatches']and result['databasesMatch']:result['status']='healthy'
    return result

def maintenance(config,now):
    raw=config.get('maintenanceUntilUtc')
    if raw is None:return False
    require(isinstance(raw,str));until=datetime.datetime.fromisoformat(raw.replace('Z','+00:00'));require(until.tzinfo is not None)
    require(until<=now+datetime.timedelta(hours=24));return until>now

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--mode',choices=['host','external','infrastructure'],required=True);parser.add_argument('--config',required=True);parser.add_argument('--connection-observation-output');parser.add_argument('--list-jobs',action='store_true');args=parser.parse_args()
    try:
        if args.mode=='infrastructure':
            from monitor_state import read_protected
            raw=read_protected(args.config,131072).decode('utf-8')
        else:
            with open(args.config,encoding='utf-8')as stream:raw=stream.read(131073)
        require(len(raw)<=131072);config=json.loads(raw)
        if args.list_jobs:
            require(args.mode=='infrastructure' and args.connection_observation_output is None)
            from monitor_config import validate as validate_infrastructure
            from job_schedule import inventory
            validate_infrastructure(config)
            print(json.dumps(dict(readOnly=True, jobs=inventory(config))));return 0
        if args.mode=='infrastructure':
            from infrastructure_monitor import run
            active=maintenance(config,datetime.datetime.now(datetime.timezone.utc))
            result=run(config,observation_output=args.connection_observation_output);result['maintenanceActive']=active
            print(json.dumps(result));return 3 if active else {'healthy':0,'warning':1,'critical':2,'unknown':2}[result['status']]
        if maintenance(config,datetime.datetime.now(datetime.timezone.utc)):result=dict(status='maintenance')
        else:result=check_host(config)if args.mode=='host'else check_external(config)
        result.update(readOnly=True,privateValuesReturned=False);print(json.dumps(result));return {'healthy':0,'unavailable':2,'maintenance':3}[result['status']]
    except Exception:
        if args.mode=='infrastructure':
            print(json.dumps(dict(version=1,kind='hrms_runtime_monitor',status='unknown',code='RUNTIME_CHECK_FAILED',
                runAtUtc=datetime.datetime.now(datetime.timezone.utc).isoformat(),expectedInventory=None,
                alertDelivery='NOT_VERIFIED',readOnly=True,privateValuesReturned=False)));return 2
        print(json.dumps(dict(status='unavailable',code='RUNTIME_CHECK_FAILED',readOnly=True,privateValuesReturned=False)));return 2
if __name__=='__main__':sys.exit(main())
