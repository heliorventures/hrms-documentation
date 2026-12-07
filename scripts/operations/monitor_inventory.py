"""Canonical registry/OID descriptors compatible with backup inventory boundaries."""
import datetime
from monitor_config import require,identifier,unique


def normalize_boundary(boundary):
    require(isinstance(boundary,dict) and {'systemIdentifier','major','registry','databases'}<=set(boundary)<= {'systemIdentifier','major','registry','databases','at'})
    identifier(boundary['systemIdentifier'],'[0-9]{1,30}')
    require(type(boundary['major'])is int and 14<=boundary['major']<=99)
    unique(boundary['databases'],'name',minimum=1)
    databases=[]
    for row in boundary['databases']:
        require({'name','oid'}<=set(row)<= {'name','oid','schemas'})
        identifier(row['name'],'[a-z][a-z0-9_]{0,62}')
        require(type(row['oid'])is int and 0<row['oid']<2**32)
        databases.append(dict(name=row['name'],oid=row['oid']))
    require(isinstance(boundary['registry'],list)and len(boundary['registry'])<=1000)
    registry=[];seen=set()
    for row in boundary['registry']:
        require(isinstance(row,dict)and set(row)=={'tenant_id','db_type','db_host','db_name','schema_name','is_active','updated_at'})
        identifier(row['tenant_id'],'[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')
        identifier(row['db_type'],'[a-zA-Z][a-zA-Z0-9_]{0,31}')
        identifier(row['db_host'],'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,254}')
        identifier(row['db_name'],'[a-z][a-z0-9_]{0,62}')
        identifier(row['schema_name'],'[a-zA-Z_][a-zA-Z0-9_]{0,62}')
        require(type(row['is_active'])is bool and isinstance(row['updated_at'],str)and len(row['updated_at'])<=64)
        instant=datetime.datetime.fromisoformat(row['updated_at'].replace('Z','+00:00'))
        require(instant.tzinfo is not None)
        pair=(row['tenant_id'],row['schema_name']);require(pair not in seen);seen.add(pair)
        registry.append(dict(row,updated_at=instant.astimezone(datetime.timezone.utc).isoformat()))
    return dict(systemIdentifier=boundary['systemIdentifier'],major=boundary['major'],
        registry=sorted(registry,key=lambda r:(r['tenant_id'],r['schema_name'])),databases=sorted(databases,key=lambda r:r['name']))


def compare_boundary(expected,actual,now,max_age):
    if expected is None:return dict(status='unknown',code='LIVE_INVENTORY_NOT_CONFIGURED',metadata={})
    if not isinstance(actual,dict)or type(actual.get('at'))not in(int,float)or not 0<=now-actual['at']<=max_age:
        return dict(status='unknown',code='LIVE_INVENTORY_NOT_OBSERVED',metadata={})
    try:left=normalize_boundary(expected);right=normalize_boundary(actual)
    except Exception:return dict(status='unknown',code='LIVE_INVENTORY_INVALID',metadata={})
    changes=[]
    if left['systemIdentifier']!=right['systemIdentifier']or left['major']!=right['major']:
        changes.append(dict(code='CLUSTER_IDENTITY_CHANGED'))
    old={r['name']:r['oid']for r in left['databases']};new={r['name']:r['oid']for r in right['databases']}
    for name in sorted(set(old)|set(new)):
        if name not in old:changes.append(dict(code='DATABASE_ADDED',database=name))
        elif name not in new:changes.append(dict(code='DATABASE_MISSING',database=name))
        elif old[name]!=new[name]:changes.append(dict(code='DATABASE_REPLACED',database=name))
    old={(r['tenant_id'],r['schema_name']):r for r in left['registry']}
    new={(r['tenant_id'],r['schema_name']):r for r in right['registry']}
    for pair in sorted(set(old)|set(new)):
        code=None
        if pair not in old:code='BINDING_ADDED'
        elif pair not in new:code='BINDING_MISSING'
        elif old[pair]['is_active']and not new[pair]['is_active']:code='BINDING_DEACTIVATED'
        elif not old[pair]['is_active']and new[pair]['is_active']:code='BINDING_REACTIVATED'
        elif any(old[pair][k]!=new[pair][k]for k in ['db_type','db_host','db_name']):code='BINDING_REMAPPED'
        elif old[pair]!=new[pair]:code='BINDING_METADATA_CHANGED'
        if code:changes.append(dict(code=code,tenantId=pair[0],schema=pair[1]))
    return dict(status='critical'if changes else'healthy',code='INVENTORY_BOUNDARY_CHANGED'if changes else'OK',
        metadata=dict(observedAt=actual['at'],changes=changes))


def boundary_sql(databases):
    names=','.join("'"+name+"'"for name in databases)
    return """SELECT jsonb_build_object('systemIdentifier',(SELECT system_identifier::text FROM pg_control_system()),
      'major',current_setting('server_version_num')::integer/10000,
      'registry',(SELECT coalesce(jsonb_agg(r ORDER BY r.tenant_id,r.schema_name),'[]') FROM
        (SELECT tenant_id::text,db_type,db_host,db_name,schema_name,is_active,updated_at::text
         FROM kabipay_ops.tenant_database) r),
      'databases',(SELECT coalesce(jsonb_agg(r ORDER BY r.name),'[]') FROM
        (SELECT datname AS name,oid::bigint AS oid FROM pg_database WHERE datname IN ("""+names+""")) r));"""
