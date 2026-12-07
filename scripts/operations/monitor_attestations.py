"""Consume persisted owner archive/restore/cutover proof; never create acceptance."""
import re
from monitor_coverage import epoch,lsn


def result(status,code,**metadata):return dict(status=status,code=code,metadata=metadata)
def digest(value):return isinstance(value,str)and re.fullmatch('[a-f0-9]{64}',value)is not None
def decimal(value):return type(value)is int and value>=0 or isinstance(value,str)and value.isdecimal()


def partition(group,expected):
    if not isinstance(group,dict)or type(group.get('members'))is not int or group['members']<1:return None
    rows=[p for p in group.get('partitions',[])if p.get('topic')==expected['topic']and p.get('partition')==expected['partition']]
    if len(rows)!=1:return None
    row=rows[0];values=[row.get(k)for k in ['start','end','committed']]
    if not all(type(n)is int for n in values)or not 0<=values[0]<=values[2]<=values[1]:return None
    return row


def private_coverage(expected,row,pg,group,now,max_age):
    if not isinstance(row,dict)or not row.get('evidence'):return result('unknown','NOT_ATTESTED')
    e=row['evidence'];m=row.get('marker')or{};c=row.get('cutover')or{}
    meta=dict(evidenceId=e.get('id'),markerId=e.get('source_marker_id'),throughPosition=e.get('through_position'),
              sourceLsn=e.get('source_lsn'),acceptedAt=e.get('accepted_at'),expiresAt=e.get('expires_at'))
    generation=expected['sourceGeneration'];scope=expected['tenantId']
    if (e.get('tenant_id')!=scope or e.get('purpose')!=expected['purpose']or e.get('producer_generation')!=generation
        or c.get('producer_generation')!=generation or c.get('source_database')!=expected['database']or c.get('source_schema')!=expected['schema']):
        return result('critical','PRIVATE_EPOCH_MISMATCH',**meta)
    if any(e.get(field)!=m.get(other)for field,other in [('source_marker_id','id'),('tenant_id','tenant_id'),
        ('producer_generation','producer_generation'),('through_position','through_position'),('source_lsn','source_lsn')]):
        return result('critical','PRIVATE_MARKER_MISMATCH',**meta)
    accepted=epoch(e.get('accepted_at'));expires=epoch(e.get('expires_at'));restored=epoch(e.get('restore_verified_at'));created=epoch(m.get('created_at'))
    if (None in [accepted,expires,restored,created]or not 0<=now-accepted<=min(600,max_age)
        or not 0<=now-created<=max_age or not restored<=accepted<expires<=accepted+3600
        or expires<=now or e.get('revoked_at')is not None):return result('critical','PRIVATE_EVIDENCE_STALE_OR_REVOKED',**meta)
    if (e.get('expected_partitions')!=1 or e.get('covered_partitions')!=1 or e.get('quarantined_rows')!=0
        or not digest(e.get('archive_sha256'))or e.get('archive_sha256')!=e.get('restore_sha256')or not digest(e.get('acceptance_sha256'))):
        return result('critical','PRIVATE_RESTORE_OR_PARTITIONS_INCOMPLETE',**meta)
    window=row.get('sourceWindow')
    if not isinstance(window,dict):return result('unknown','PRIVATE_POSITION_INDEX_REQUIRED',**meta)
    if type(window.get('count'))is not int or window['count']>=201 or window.get('scopeUnknown')is not False:
        return result('unknown','PRIVATE_SOURCE_WINDOW_NOT_ATTESTED',**meta)
    through=e.get('through_position');latest=window.get('latestPosition')
    if type(through)is not int or type(latest)is not int or through<0 or latest>through:
        return result('critical','PRIVATE_SOURCE_ADVANCED',**meta)
    source=lsn(e.get('source_lsn'))
    slots=[s for s in (pg or{}).get('slots',[])if s.get('name')==expected['slot']and s.get('database')==expected['database']]
    if len(slots)!=1 or not slots[0].get('active')or source is None or (lsn(slots[0].get('confirmedLsn'))or-1)<source:
        return result('unknown','PRIVATE_CONNECTOR_NOT_CONFIRMED',**meta)
    archives=row.get('initialArchives',[])
    for archive in expected['initialArchives']:
        matches=[a for a in archives if a.get('table')==archive['table']and a.get('manifestId')==archive['manifestId']
            and a.get('sha256')==archive['sha256']and a.get('verified')is True]
        if len(matches)!=1:return result('unknown','PRIVATE_INITIAL_ARCHIVE_NOT_ATTESTED',**meta)
    p=partition(group,expected);checkpoint=row.get('checkpoint')or{}
    if p is None:return result('unknown','PRIVATE_GROUP_NOT_OBSERVED',**meta)
    if checkpoint.get('sourceGeneration')!=str(generation)or not decimal(checkpoint.get('offset')):
        return result('critical','PRIVATE_CHECKPOINT_GENERATION_INCOMPLETE',**meta)
    offset=int(checkpoint['offset'])
    if not p['start']<=offset+1<=p['end']or offset+1<p['end']:return result('critical','PRIVATE_CHECKPOINT_BEHIND',**meta)
    return result('healthy','PRIVATE_RANGE_ATTESTED',checkpointOffset=str(offset),startOffset=p['start'],endOffset=p['end'],**meta)


def control_coverage(expected,row,group,now,max_age):
    if not isinstance(row,dict)or not row.get('evidence'):return result('unknown','NOT_ATTESTED')
    e=row['evidence'];c=row.get('cutover')or{};checkpoint=row.get('checkpoint')or{}
    meta=dict(evidenceId=e.get('id'),retentionBefore=e.get('retention_before'),acceptedAt=e.get('accepted_at'),expiresAt=e.get('expires_at'))
    if (e.get('id')!=expected['evidenceId']or e.get('source_kind')!='control'or e.get('source_tenant_id')!=expected['tenantId']
        or e.get('organization_id')is not None or e.get('cutover_id')!=expected['cutoverId']or e.get('manifest_sha256')!=expected['manifestSha256']
        or not digest(e.get('restore_sha256'))):return result('critical','CONTROL_EVIDENCE_SCOPE_MISMATCH',**meta)
    times=[epoch(e.get(k))for k in ['accepted_at','capture_verified_at','history_verified_at','consumer_verified_at','restore_verified_at','legacy_cutover_accepted_at']]
    expires=epoch(e.get('expires_at'));before=epoch(e.get('retention_before'))
    if any(t is None or t>now for t in times)or expires is None or expires<=now or before is None or before>now:
        return result('critical','CONTROL_EVIDENCE_STALE',**meta)
    if now-times[0]>max_age or now-times[1]>max_age:return result('critical','CONTROL_EVIDENCE_STALE',**meta)
    accepted=epoch(c.get('accepted_at'));stopped=epoch(c.get('legacy_stopped_at'));verified=epoch(c.get('replacements_verified_at'))
    if (c.get('id')!=expected['cutoverId']or c.get('source_kind')!='control'or c.get('source_tenant_id')!=expected['tenantId']
        or c.get('organization_id')is not None or not c.get('legacy_consumer_group')or not digest(c.get('reconciliation_sha256'))
        or 'control_history'not in c.get('replacement_roles',[])or None in [accepted,stopped,verified]
        or not stopped<=accepted<=now or not verified<=accepted):return result('critical','CONTROL_CUTOVER_INCOMPLETE',**meta)
    offsets=[]
    for topic in c.get('legacy_final_offsets',[]):
        if topic.get('topic')==expected['topic']:
            offsets.extend(p.get('offset')for p in topic.get('partitions',[])if p.get('partition')==expected['partition'])
    if len(offsets)!=1 or not decimal(offsets[0]):return result('critical','CONTROL_OFFSET_RANGE_MISSING',**meta)
    if checkpoint.get('state')in ['PARTIAL','QUARANTINED']:return result('critical','CONTROL_CHECKPOINT_QUARANTINED',**meta)
    if checkpoint.get('state')!='READY'or not decimal(checkpoint.get('offset')):return result('unknown','CONTROL_CHECKPOINT_NOT_ATTESTED',**meta)
    p=partition(group,expected)
    if p is None:return result('unknown','CONTROL_GROUP_NOT_OBSERVED',**meta)
    offset=int(checkpoint['offset'])
    if offset+1<int(offsets[0])or not p['start']<=offset+1<=p['end']or offset+1<p['end']:
        return result('critical','CONTROL_CHECKPOINT_BEHIND',**meta)
    return result('healthy','CONTROL_RANGE_ATTESTED',checkpointOffset=str(offset),startOffset=p['start'],endOffset=p['end'],**meta)
