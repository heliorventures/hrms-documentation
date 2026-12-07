"""Read persisted source-owned capture proof; never write/clear attestations."""
import datetime
import re

ROLES = ('inbox', 'history', 'reporting')


def epoch(raw):
    if not isinstance(raw, str): return None
    try:
        value = datetime.datetime.fromisoformat(raw.replace('Z', '+00:00'))
        return value.timestamp() if value.tzinfo is not None else None
    except ValueError: return None


def lsn(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9A-Fa-f]{1,8}/[0-9A-Fa-f]{1,8}', value): return None
    high, low = value.split('/')
    return (int(high, 16) << 32) | int(low, 16)


def evaluate_organization(expected, row, now, max_age):
    def result(status, code, **metadata): return dict(status=status, code=code, metadata=metadata)
    if not isinstance(row, dict) or not row.get('markerId'): return result('unknown', 'NOT_ATTESTED')
    observed = epoch(row.get('sourceMarkerAt'))
    metadata = dict(markerId=row['markerId'], sourceMarkerAt=row.get('sourceMarkerAt'),
                    membershipVersion=row.get('membershipVersion'), sourceLsn=row.get('sourceLsn'),
                    cdcLsn=row.get('cdcLsn'), offsets=[])
    if row.get('classification') != 'ACTIVE' or row.get('membershipVersion') != expected['membershipVersion']:
        return result('critical', 'COVERAGE_EPOCH_INCOMPLETE', **metadata)
    if observed is None or not -5 <= now-observed <= max_age: return result('critical', 'COVERAGE_MARKER_STALE', **metadata)
    source = lsn(row.get('sourceLsn')); confirmed = lsn(row.get('cdcLsn'))
    if row.get('bootstrapComplete') is not True or source is None or confirmed is None or confirmed < source:
        return result('critical', 'COVERAGE_CDC_UNCONFIRMED', **metadata)
    if sorted(row.get('expectedPartitions', [])) != sorted(expected['partitions']):
        return result('critical', 'COVERAGE_PARTITIONS_CHANGED', **metadata)
    for role in ROLES:
        for partition in expected['partitions']:
            matches = [b for b in row.get('barriers', []) if b.get('role') == role and b.get('partition') == partition]
            if len(matches) != 1: return result('critical', 'COVERAGE_BARRIER_MISSING', **metadata)
            barrier = matches[0]; offset = barrier.get('offset'); checkpoint = barrier.get('checkpointOffset')
            if barrier.get('state') in ['PARTIAL', 'QUARANTINED']:
                return result('critical', 'COVERAGE_STICKY_FAILURE', **metadata)
            if barrier.get('state') != 'READY' or type(offset) is not int or offset < 0 or type(checkpoint) is not int or checkpoint < offset:
                return result('critical', 'COVERAGE_BARRIER_INCOMPLETE', **metadata)
            metadata['offsets'].append(dict(role=role, partition=partition, barrierOffset=offset, checkpointOffset=checkpoint))
    return result('healthy', 'OK', **metadata)


def organization_sql(row, max_age=600):
    # All literals are strictly validated UUIDs/topic/epoch in monitor_config before use.
    organization = row['organizationId']; tenant = row['tenantId']; membership = row['membershipId']
    version = row['membershipVersion']; topic = row['topic']
    return f"""SELECT jsonb_build_object(
      'markerId',m.marker_id,'membershipVersion',m.membership_version,
      'sourceMarkerAt',m.source_marker_at,'sourceLsn',m.source_lsn,'cdcLsn',m.cdc_lsn,
      'bootstrapComplete',m.bootstrap_complete,'expectedPartitions',m.expected_partitions,
      'classification',CASE WHEN kabipay_ops.organization_capture_healthy(
        m.organization_id,m.source_tenant_id,ARRAY['inbox','history','reporting']::text[],{max_age})
        AND EXISTS(SELECT 1 FROM kabipay_ops.organization_company_capture accepted
          WHERE accepted.organization_id=m.organization_id AND accepted.source_tenant_id=m.source_tenant_id
            AND accepted.membership_id='{membership}'::uuid AND accepted.membership_version={version}
            AND accepted.topic=m.topic) THEN 'ACTIVE' ELSE 'NONE' END,
      'barriers',(SELECT coalesce(jsonb_agg(jsonb_build_object('role',b.consumer_role,
        'partition',b.partition_id,'offset',b.kafka_offset,'state',c.state,
        'checkpointOffset',c.kafka_offset)),'[]')
        FROM kabipay_ops.organization_capture_barrier b LEFT JOIN kabipay_ops.organization_consumer_checkpoint c
          ON c.consumer_role=b.consumer_role AND c.organization_id=m.organization_id
          AND c.source_tenant_id=m.source_tenant_id AND c.topic=m.topic AND c.partition_id=b.partition_id
        WHERE b.marker_id=m.marker_id))
      FROM kabipay_ops.organization_capture_marker m
      WHERE m.organization_id='{organization}'::uuid AND m.source_tenant_id='{tenant}'::uuid
        AND m.topic='{topic}' ORDER BY m.source_marker_at DESC,m.marker_id DESC LIMIT 1;"""
