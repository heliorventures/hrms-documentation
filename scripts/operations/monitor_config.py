"""Strict operator-owned metadata inventory. No commands or SQL in configuration."""
import re
from pathlib import Path


def require(condition):
    if not condition:
        raise ValueError('INVALID_MONITOR_CONFIGURATION')


def identifier(value, pattern=r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,199}'):
    require(isinstance(value, str) and re.fullmatch(pattern, value) is not None)
    return value


def unique(rows, key=None, minimum=0, maximum=100):
    require(isinstance(rows, list) and minimum <= len(rows) <= maximum)
    values = [row[key] if key else row for row in rows]
    require(len(set(values)) == len(values))


def validate(config):
    require(isinstance(config, dict) and set(config) <= {
        'version', 'timeoutSeconds', 'deadlineSeconds', 'inventorySha256', 'postgresContainer',
        'inventory', 'stateDirectory', 'diskPath', 'connectTls', 'kafka', 'backupManifestFile',
        'restoreReceiptFile', 'externalHeartbeatFile', 'coverageIntervalSeconds',
        'maintenanceUntilUtc', 'thresholds', 'clickhouse', 'jobs'})
    from job_schedule import validate_jobs
    validate_jobs(config.get('jobs', {}))
    require(type(config.get('version')) is int and config['version'] == 1)
    for name, low, high, default in [('timeoutSeconds', 1, 30, 5), ('deadlineSeconds', 1, 40, 35),
                                     ('coverageIntervalSeconds', 60, 3600, 300)]:
        value = config.get(name, default)
        require(type(value) is int and low <= value <= high)
    identifier(config.get('postgresContainer'), r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}')
    if 'inventorySha256' in config: identifier(config['inventorySha256'], '[a-f0-9]{64}')
    inv = config.get('inventory')
    required = {'systemId', 'databases', 'containers', 'slots', 'connectors', 'groups', 'coverage'}
    require(isinstance(inv, dict) and required <= set(inv) <= required | {'checkpoints','metadataDatabase','boundary','controlCoverage','privateCoverage'})
    identifier(inv.get('systemId'), '[0-9]{1,30}')
    unique(inv['databases'], minimum=1)
    for name in inv['databases']: identifier(name, '[a-z][a-z0-9_]{0,62}')
    unique(inv['containers'], minimum=1)
    for name in inv['containers']: identifier(name, '[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}')
    require(config['postgresContainer'] in inv['containers'])
    if 'metadataDatabase'in inv or'boundary'in inv:
        from monitor_inventory import normalize_boundary
        require(inv.get('metadataDatabase')in inv['databases'])
        boundary=normalize_boundary(inv.get('boundary'))
        require(boundary['systemIdentifier']==inv['systemId'])
        require([r['name']for r in boundary['databases']]==sorted(inv['databases']))
    for field in ['slots', 'connectors', 'groups', 'coverage']: unique(inv[field], 'id' if field == 'coverage' else 'name')
    for row in inv['slots']:
        require(set(row) == {'name', 'database', 'role'} and row['database'] in inv['databases'])
        for key in ['name', 'role']: identifier(row[key], '[a-z][a-z0-9_]{0,62}')
    for row in inv['connectors']:
        fields={'name','host','database','role','slot','tasks'}
        require(fields<=set(row)<=fields|{'sourceHost'})
        if'sourceHost'in row:identifier(row['sourceHost'],'[a-zA-Z0-9][a-zA-Z0-9_.:-]{0,254}')
        identifier(row['name']); identifier(row['host'], '[a-z][a-z0-9.-]{0,127}')
        require(row['database'] in inv['databases'])
        require(any(s == dict(name=row['slot'], database=row['database'], role=row['role']) for s in inv['slots']))
        unique(row['tasks'], minimum=1, maximum=32)
        require(all(type(n) is int and 0 <= n <= 31 for n in row['tasks']))
    for group in inv['groups']:
        require(set(group) == {'name', 'partitions'}); identifier(group['name'])
        require(isinstance(group['partitions'], list) and 1 <= len(group['partitions']) <= 128)
        pairs = []
        for part in group['partitions']:
            require(set(part) == {'topic', 'partition'}); identifier(part['topic'])
            require(type(part['partition']) is int and 0 <= part['partition'] <= 127)
            pairs.append((part['topic'], part['partition']))
        require(len(pairs) == len(set(pairs)))
    for row in inv['coverage']:
        require(set(row) == {'id', 'database', 'organizationId', 'tenantId', 'membershipId',
                             'membershipVersion', 'topic', 'partitions'})
        identifier(row['id']); identifier(row['topic']); require(row['database'] in inv['databases'])
        require(row['id']not in ['control-private','inventoryBoundary'])
        for key in ['organizationId', 'tenantId', 'membershipId']:
            identifier(row[key], '[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')
        require(type(row['membershipVersion']) is int and row['membershipVersion'] > 0)
        unique(row['partitions'], minimum=1, maximum=128)
        require(all(type(n) is int and 0 <= n <= 127 for n in row['partitions']))
    unique(inv.get('checkpoints', []), 'id')
    for row in inv.get('checkpoints', []):
        require(row.get('kind') in ['control', 'audit', 'delivery', 'operator_audit'])
        fields = {'id', 'kind', 'topic', 'partition'}
        if row['kind'] != 'control': fields |= {'scopeId', 'sourceGeneration'}
        require(set(row) == fields); identifier(row['id']); identifier(row['topic'])
        require(type(row['partition']) is int and 0 <= row['partition'] <= 127)
        if row['kind'] != 'control':
            identifier(row['scopeId'], '[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')
            require(type(row['sourceGeneration']) is int and 0 < row['sourceGeneration'] < 2**63)
    for domain in ['controlCoverage','privateCoverage']:
        unique(inv.get(domain,[]),'id')
        for row in inv.get(domain,[]):
            common={'id','database','tenantId','topic','partition','group'}
            fields=common|({'evidenceId','manifestSha256','cutoverId'}if domain=='controlCoverage'else{'schema','purpose','sourceGeneration','slot','initialArchives'})
            require(set(row)==fields);identifier(row['id']);identifier(row['topic']);identifier(row['group'])
            require(row['database']in inv['databases']and row['partition']==0 and type(row['partition'])is int)
            identifier(row['tenantId'],'[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')
            require(any(g['name']==row['group']and dict(topic=row['topic'],partition=0)in g['partitions']for g in inv['groups']))
            if domain=='controlCoverage':
                for key in ['evidenceId','cutoverId']:identifier(row[key],'[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')
                identifier(row['manifestSha256'],'[a-f0-9]{64}')
            else:
                identifier(row['schema'],'[a-zA-Z_][a-zA-Z0-9_]{0,62}')
                require(row['purpose']in ['audit','delivery','operator_audit'])
                require(row['purpose']!='operator_audit'or row['schema']=='kabipay_ops')
                require(type(row['sourceGeneration'])is int and 0<row['sourceGeneration']<=9007199254740991)
                require(any(s['name']==row['slot']and s['database']==row['database']for s in inv['slots']))
                unique(row['initialArchives'],'table',minimum=1,maximum=3)
                tables={'audit':['audit_log'],'operator_audit':['operator_audit_log'],'delivery':['outbox_event','webhook_delivery_log','employee_finance_outbox']}[row['purpose']]
                require(sorted(a['table']for a in row['initialArchives'])==sorted(tables))
                for archive in row['initialArchives']:
                    require(set(archive)=={'table','manifestId','sha256'})
                    identifier(archive['manifestId'],'[a-f0-9]{8}-[a-f0-9]{4}-[1-8][a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}')
                    identifier(archive['sha256'],'[a-f0-9]{64}')
    for key in ['stateDirectory', 'diskPath', 'backupManifestFile', 'restoreReceiptFile', 'externalHeartbeatFile']:
        if key in config: require(isinstance(config[key], str) and Path(config[key]).is_absolute() and '\x00' not in config[key])
    if 'connectTls' in config:
        require(set(config['connectTls']) == {'caFile', 'certFile', 'keyFile'})
        for path in config['connectTls'].values(): require(isinstance(path, str) and path.startswith('/'))
    if 'kafka' in config:
        require(set(config['kafka']) == {'container', 'propertiesFile'})
        identifier(config['kafka']['container'], '[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}')
        require(re.fullmatch('/[a-zA-Z0-9/_.-]{1,240}', config['kafka']['propertiesFile']) is not None)
    if 'clickhouse' in config:
        require(set(config['clickhouse']) == {'container', 'configFile', 'trackedLimitBytes'})
        identifier(config['clickhouse']['container'], '[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}')
        require(re.fullmatch('/[a-zA-Z0-9/_.-]{1,240}', config['clickhouse']['configFile']) is not None)
        require(type(config['clickhouse']['trackedLimitBytes']) is int and 0 < config['clickhouse']['trackedLimitBytes'] < 2**63)
    limits = config.get('thresholds', {})
    defaults = dict(hostWarningPercent=15, hostCriticalPercent=8, containerWarningPercent=80,
                    containerCriticalPercent=90, sustainedSeconds=120, walWarningBytes=1024**3,
                    walCriticalBytes=4*1024**3, backupMaxAgeSeconds=86400, restoreMaxAgeSeconds=604800,
                    heartbeatMaxAgeSeconds=180, coverageMaxAgeSeconds=600)
    require(isinstance(limits, dict) and set(limits) <= set(defaults))
    for value in limits.values(): require(type(value) is int and 1 <= value <= 10**15)
    resolved = defaults | limits
    require(0 < resolved['hostCriticalPercent'] < resolved['hostWarningPercent'] < 100)
    require(0 < resolved['containerWarningPercent'] < resolved['containerCriticalPercent'] < 100)
    require(resolved['walWarningBytes'] < resolved['walCriticalBytes'])
    require(resolved['sustainedSeconds'] <= 86400)
    require(resolved['coverageMaxAgeSeconds'] <= 3600)
    require(sum(len(inv.get(k, [])) for k in ['containers', 'slots', 'connectors', 'groups', 'coverage', 'checkpoints','controlCoverage','privateCoverage']) <= 400)
    return resolved
