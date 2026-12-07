"""Narrow shared capacity observation and protected atomic export."""
import datetime
import json
import os
from pathlib import Path
import stat
import tempfile
from monitor_state import read_protected


def connection_observation(pg, inventory, now):
    if not isinstance(pg,dict) or pg.get('systemId')!=inventory['systemId'] or pg.get('databases')!=sorted(inventory['databases']): return None
    fields=dict(maxConnections='maxConnections',reservedConnections='normalReservedConnections',
                superuserReservedConnections='superuserReservedConnections',maxWalSenders='maxWalSenders',maxReplicationSlots='maxReplicationSlots')
    server={key:pg.get(source) for key,source in fields.items()}
    if not all(type(value)is int and value>=0 for value in server.values()): return None
    if server['maxConnections']<=server['reservedConnections']+server['superuserReservedConnections']: return None
    clients=pg.get('clients')
    if not isinstance(clients,list) or len(clients)>2000: return None
    result=[];seen=set()
    for row in clients:
        if not isinstance(row,dict):return None
        if not all(isinstance(row.get(key),str) and 1<=len(row[key])<=63 and all(ord(c)>=32 for c in row[key]) for key in ['database','role']): return None
        count=row.get('connections');pair=(row['database'],row['role'])
        if type(count)is not int or count<0 or pair in seen:return None
        seen.add(pair);result.append(dict(database=row['database'],role=row['role'],connections=count))
    if sum(r['connections'] for r in result)!=pg.get('connections'):return None
    return dict(version=1,kind='hrms_connection_observation',systemIdentifier=pg['systemId'],
        observedAtUtc=datetime.datetime.fromtimestamp(now,datetime.timezone.utc).isoformat().replace('+00:00','Z'),
        server=server,clients=sorted(result,key=lambda row:(row['database'],row['role'])))


def write_observation(path,observation):
    if not isinstance(observation,dict) or observation.get('kind')!='hrms_connection_observation':
        raise ValueError('CAPACITY_OBSERVATION_UNAVAILABLE')
    path=Path(path)
    if not path.is_absolute() or not path.parent.is_dir() or path.parent.is_symlink():raise ValueError('OBSERVATION_DIRECTORY_INVALID')
    info=path.parent.stat()
    if os.name!='nt' and (info.st_uid!=os.geteuid() or info.st_mode&0o077):raise ValueError('OBSERVATION_DIRECTORY_NOT_PRIVATE')
    if path.is_symlink():raise ValueError('OBSERVATION_TARGET_INVALID')
    if path.exists():read_protected(path)
    raw=json.dumps(observation,separators=(',',':'),allow_nan=False).encode()
    if len(raw)>262144:raise ValueError('OBSERVATION_SIZE_LIMIT')
    descriptor,temporary=tempfile.mkstemp(prefix='.observation-',dir=path.parent)
    try:
        with os.fdopen(descriptor,'wb')as stream:
            stream.write(raw);stream.flush();os.fsync(stream.fileno())
        os.replace(temporary,path)
    finally:
        if os.path.exists(temporary):os.unlink(temporary)
