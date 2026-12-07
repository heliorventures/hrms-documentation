"""Fixed bounded metadata queries over accepted source-owner evidence tables."""


def private_sql(row):
    schema='"'+row['schema']+'"';scope=row['tenantId'];purpose=row['purpose'];generation=row['sourceGeneration']
    table='organization_outbox'if purpose=='operator_audit'else'company_event_outbox'
    return f"""SELECT jsonb_build_object('evidence',to_jsonb(e),'marker',to_jsonb(m),'cutover',
      jsonb_build_object('producer_generation',c.producer_generation,'source_database',c.source_database,'source_schema',c.source_schema),
      'sourceWindow',CASE WHEN EXISTS(SELECT 1 FROM pg_index i JOIN pg_class ci ON ci.oid=i.indexrelid
        JOIN pg_am am ON am.oid=ci.relam JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attname='source_position'
        WHERE i.indrelid='{schema}.{table}'::regclass AND i.indisvalid AND i.indisready
          AND i.indpred IS NULL AND i.indkey[0]=a.attnum AND am.amname='btree')
      THEN (WITH recent AS MATERIALIZED(SELECT o.id,o.source_position,o.source_tenant_id,o.event_stream
        FROM {schema}.{table} o WHERE o.source_position>e.through_position ORDER BY o.source_position LIMIT 201),
        nonpulse AS(SELECT o.* FROM recent o WHERE o.event_stream='{purpose}' AND NOT EXISTS(
          SELECT 1 FROM {schema}.private_capture_pulse p WHERE p.event_id=o.id
            AND p.published_position=o.source_position AND p.purpose=o.event_stream))
        SELECT jsonb_build_object('count',(SELECT count(*) FROM recent),
          'latestPosition',coalesce(max(source_position) FILTER(WHERE source_tenant_id::text='{scope}'),e.through_position),
          'scopeUnknown',coalesce(bool_or(source_tenant_id IS NULL),false)) FROM nonpulse)
      ELSE NULL END)
      FROM {schema}.private_capture_evidence e JOIN {schema}.private_capture_source_marker m
        ON m.id=e.source_marker_id AND m.tenant_id=e.tenant_id
      JOIN {schema}.private_source_cutover c ON c.tenant_id=e.tenant_id
      WHERE e.tenant_id='{scope}'::uuid AND e.purpose='{purpose}' AND e.producer_generation={generation}
      ORDER BY e.accepted_at DESC,e.id DESC LIMIT 1;"""


def control_sql(row):
    evidence=row['evidenceId'];scope=row['tenantId'];cutover=row['cutoverId']
    return f"""SELECT jsonb_build_object('evidence',to_jsonb(e),'cutover',to_jsonb(c))
      FROM kabipay_ops.organization_retention_evidence e JOIN kabipay_ops.organization_delivery_cutover c ON c.id=e.cutover_id
      WHERE e.id='{evidence}'::uuid AND e.source_kind='control' AND e.source_tenant_id='{scope}'::uuid
        AND c.id='{cutover}'::uuid AND c.source_kind='control' AND c.source_tenant_id=e.source_tenant_id LIMIT 1;"""


def initial_archive_sql(row,archive):
    scope=row['tenantId'];purpose=row['purpose'];generation=row['sourceGeneration'];database=row['database'];schema=row['schema']
    table=archive['table'];manifest=archive['manifestId'];digest=archive['sha256']
    return f"""SELECT toString(manifest_id) AS manifestId FROM private_history.{purpose}_coverage FINAL
      WHERE scope_id='{scope}' AND manifest_id='{manifest}' AND source_generation>0 AND source_generation<={generation}
        AND source_database='{database}' AND source_schema='{schema}' AND source_table='{table}'
        AND source_sha256='{digest}' AND restored_sha256='{digest}' AND revoked=0 AND accepted_at<=now64(6)
        AND coverage_kind='INITIAL_ARCHIVE' AND expires_at IS NULL LIMIT 2 FORMAT JSONEachRow"""
