# Runtime monitoring

`scripts/operations/check_runtime.py` has three one-shot modes. Existing `host` and `external` availability configurations remain supported. `infrastructure` adds numeric host/PostgreSQL/CDC/Kafka/ClickHouse checks, expected-inventory results, a protected heartbeat, deduplicated failure/recovery transitions and a shared connection-capacity observation. It creates no permanent container and performs no restart, repair, source write, offset reset or slot change.

The service and timer files are installation templates. This change does not install or activate a schedule, access production or establish verified alert delivery. A destination, controlled failure/recovery/missed-run exercise and acknowledged receiver receipt remain activation gates. The CLI emits local JSON only; there is no webhook, email or shell-command receiver configuration.

## Configuration and installation preparation

Use Linux Python 3.9 or newer with the standard library, the existing Docker Unix socket and existing owner administration tools. Prepare a root-owned `/etc/hrms-monitor` directory with mode `0700`, configuration and copied receipts with mode `0600`, and root-owned executable code under `/opt/hrms-monitor`. Install **all** Python modules from `scripts/operations`, not only the entry point. The systemd template creates `/var/lib/hrms-monitor` with mode `0700`; its `StateDirectory` remains writable with `ProtectSystem=strict`. The unit uses a 45-second watchdog, explicit `UMask=0077`, and no automatic restart action. The timer requests one-minute cadence with one-second accuracy and up to five seconds of jitter. No `enable`, `start` or schedule activation command is part of this preparation.

Start from `infrastructure.example.json`; its unresolved cluster ID deliberately fails validation. Convert an existing `host` configuration's `expectedSystemId` to `inventory.systemId`, `expectedDatabases` to `inventory.databases`, and `container` to `postgresContainer` plus `inventory.containers`. Use the reviewed deployment catalogue and registry to populate every required active component. Include only expected active CDC slots/connectors; company databases without a CDC stream do not acquire a fabricated expected slot. Empty lists explicitly identify unconfigured domains; they do not prove fleet coverage.

The required inventory contains `systemId`, `databases`, `containers`, `slots`, `connectors`, `groups` and `coverage`. Configure `metadataDatabase` and `boundary` together to observe current fleet membership; without them `fleet-inventory` is unknown. Optional `checkpoints` names fixed ClickHouse checkpoint reads. Duplicate or malformed identifiers, unexpected fields, missing databases and arbitrary command/SQL configuration are rejected. Keep tenant identifiers, private paths and production mappings outside shared commits.

Copy the protected canonical backup manifest's `inventoryBoundary` into `inventory.boundary`: `{systemIdentifier, major, registry, databases}`. Each database descriptor contains `name`, numeric `oid`, and optionally `schemas`. Each registry row contains exactly `tenant_id`, `db_type`, `db_host`, `db_name`, `schema_name`, boolean `is_active`, and timezone-bearing `updated_at`. Include inactive mappings, and do not suppress newly discovered rows. The configured database names must match the boundary's name/OID set and include `metadataDatabase`. The monitor compares registry metadata and database OIDs; `schemas` is tolerated for direct manifest compatibility, while schema mappings are compared through the registry. It does not claim a fresh cross-database schema/content inventory.

Optional fields have these exact shapes:

```json
{
  "connectTls": {
    "caFile": "/etc/hrms-monitor/connect-ca.pem",
    "certFile": "/etc/hrms-monitor/connect-admin.pem",
    "keyFile": "/etc/hrms-monitor/connect-admin.key"
  },
  "kafka": {
    "container": "kafka",
    "propertiesFile": "/etc/kafka/secrets/admin.properties"
  },
  "clickhouse": {
    "container": "clickhouse",
    "configFile": "/etc/clickhouse-client/monitor.xml",
    "trackedLimitBytes": 2147483648
  },
  "backupManifestFile": "/etc/hrms-monitor/latest-manifest.json",
  "restoreReceiptFile": "/etc/hrms-monitor/latest-restore-receipt.json",
  "externalHeartbeatFile": "/etc/hrms-monitor/external-agent-heartbeat.json"
}
```

This example's names and memory allocation are illustrative. Review actual container names, accessible owner TLS identities and the resolved memory allocation. The Connect HTTPS hostname must match its certificate; each request is restricted to the configured connector's `config` or `status` GET route on port 8443 with no proxy or redirect. TLS files are referenced privately and never printed. Kafka reads the existing protected properties file **inside** its owner container, using fixed `/opt/kafka/bin/kafka-consumer-groups.sh` and `kafka-get-offsets.sh`, `kafka:9092`, and `--command-config`. ClickHouse reads its protected client XML **inside** its container. Both containers must provide GNU `timeout` with `--kill-after`; an unavailable tool is an unknown check. No secret is copied into command arguments. Do not change listener/TLS/ACL configuration simply to make monitoring work.

Inventory entry examples:

```json
{
  "slots": [{"name":"source_slot","database":"company_database","role":"company_cdc"}],
  "connectors": [{"name":"organization-company-example","host":"connect-example","database":"company_database","role":"company_cdc","slot":"source_slot","sourceHost":"postgres","tasks":[0]}],
  "groups": [{"name":"organization-history-example","partitions":[{"topic":"organization.company.example","partition":0}]}],
  "coverage": [{"id":"organization-example","database":"metadata_database","organizationId":"00000000-0000-4000-8000-000000000001","tenantId":"00000000-0000-4000-8000-000000000002","membershipId":"00000000-0000-4000-8000-000000000003","membershipVersion":1,"topic":"organization.company.example","partitions":[0]}],
  "checkpoints": [
    {"id":"control","kind":"control","topic":"organization.control.metadata","partition":0},
    {"id":"private-audit","kind":"audit","topic":"organization.audit.example","partition":0,"scopeId":"00000000-0000-4000-8000-000000000002","sourceGeneration":1}
  ]
}
```

Checkpoint `kind` is `control`, `audit`, `delivery` or `operator_audit`; private entries require scope and generation. Connector `sourceHost` binds the observed `database.hostname` to the reviewed PostgreSQL endpoint; without that binding, a running connector remains unknown even when its database/role/slot names match. The operator must verify that endpoint resolves to the monitored cluster. Organization coverage always requires `inbox`, `history` and `reporting` for every configured partition. It reads the actual `kabipay_ops.organization_capture_healthy` contract, accepted membership/topic and persisted marker/barrier/checkpoint tables. It never calls the classification function that acquires row locks inside a read-only transaction. A source marker may prove a fresh idle source; old business-event timestamps alone do not classify it as stale. Missing migration/grants, denied rows, incomplete epochs, sticky `PARTIAL`/`QUARANTINED` and absent barriers cannot report healthy. The existing owner reader grants/RLS must admit every required role; filtering is not permission to claim complete coverage.

## Bounds and interpretation

Every PostgreSQL query uses `BEGIN READ ONLY`, a five-second statement timeout and a one-second lock timeout. The fixed query checks system/database identity, ordinary connection usage, all five connection/replication settings, aggregate ordinary clients by database/role and required slot metadata. No query text, process environments, business rows, connection strings or raw errors are emitted. PostgreSQL collection reuses the existing local owner socket inside the configured PostgreSQL container; there is no new password transport or arbitrary remote SQL option.

Commands have a configurable per-command timeout (1–30 seconds), one overall command budget (1–40 seconds, default 35), 256 KiB output limit and process-tree cancellation. Linux uses owned process sessions; Windows test execution uses kernel Job Objects. Container Kafka/ClickHouse commands additionally have fixed in-container timeouts so killing a Docker client does not leave an unlimited Java/client command. Inventory checks that cannot finish within the budget remain unknown; configure an achievable inventory and verify actual fleet timings before activation. The systemd watchdog also bounds the entire service execution.

Host memory reads `MemAvailable` and `MemTotal`; container memory reads Linux cgroup v2 `memory.current` and `memory.max`. Container-init process RSS is a separate value, not the cgroup total. Unsupported cgroup v1, unreadable accounting and unlimited/zero container limits remain unknown. ClickHouse `MemoryTracking` is reported separately against its explicitly configured tracked-memory allocation; it is not substituted for container accounting. The disk check measures the configured host filesystem, so choose the volume containing retained PostgreSQL WAL and record separate storage layouts as an uncovered boundary.

Default sustained thresholds are host available memory below 15% warning / 8% critical, container or tracked memory above 80% / 90%, with 120 seconds required for critical sustained memory pressure. Initial bad samples warn immediately; healthy or missing intervals reset the sustained timer. Availability, identity mismatch, invalid offsets, failed tasks and lost required WAL are immediate failures. WAL retention warns at 1 GiB and becomes critical at 4 GiB or disk-relative pressure. A null safe-WAL size is healthy only with an observed unlimited `max_slot_wal_keep_size=-1` and valid slot status; otherwise it is unknown. Invalidated/lost/unreserved slots fail. Streaming feedback compares observed position/feedback changes across runs; it never uses the defective JDBC absolute reply timestamp age. Feedback alone does not establish business history completeness.

Kafka observes group members and each topic/partition's start, end and committed offsets. Offset zero is valid; unset/negative commits, removed/additional partitions, inactive groups and offsets outside retention fail. Nonzero lag warns immediately, then becomes critical when sustained; growth is separately reported. Lag is an offset count, not an elapsed-time estimate.

Pipeline marker reads run every `coverageIntervalSeconds` (default 300). Protected cached rows retain the original marker/collection times; caching never refreshes source evidence. Standalone control/private checkpoint collectors expose only fixed metadata columns from the real `FINAL` checkpoint contracts; a checkpoint by itself remains `CHECKPOINT_OBSERVED_NOT_ATTESTED`. Sticky control quarantine is critical.

Configure `inventory.controlCoverage` and `inventory.privateCoverage` to compose actual persisted owner attestations. Control entries contain `{id,database,tenantId,evidenceId,manifestSha256,cutoverId,topic,partition,group}`. They bind accepted `organization_retention_evidence` to the exact `organization_delivery_cutover`, all six capture/history/consumer/restore/acceptance timestamps, unexpired evidence and manifest/restore hashes, replacement `control_history` role and legacy final offset range, plus a current nonquarantined `READY` ClickHouse checkpoint and observed Kafka retained range/end. A healthy result attests that named bounded range; it does not claim an atomic whole-fleet history proof.

Private entries contain `{id,database,schema,tenantId,purpose,sourceGeneration,slot,topic,partition,group,initialArchives}`. `purpose` is `audit`, `delivery` or `operator_audit`; each `initialArchives` entry is `{table,manifestId,sha256}`. Require all canonical initial source tables: `audit_log`, `operator_audit_log`, or all three delivery tables `outbox_event`, `webhook_delivery_log`, `employee_finance_outbox`. The referenced group/topic/partition and slot/database must also appear in ordinary expected inventory. Canonical contracts currently admit partition zero only. Metadata operator audit uses schema `kabipay_ops`.

Private composition reads accepted source-owner `private_capture_evidence`, its immutable `private_capture_source_marker`, current `private_source_cutover` generation, exact marker/LSN/position binding, fresh nonrevoked archive/restore hashes, full partitions and zero quarantine. It also requires an active source slot confirmed through the marker, actual permanent `INITIAL_ARCHIVE` ClickHouse coverage for every configured source table, the matching-generation private checkpoint and the observed Kafka end/retained range. A zero-row fresh idle proof is valid. The monitor consumes evidence previously accepted by the owner; it never runs the decrypt/restore verifier, tick/pulse publisher, acceptance function or retention operation.

To detect source advance without hashing business envelopes, the routine private query inspects at most 201 post-cutoff outbox identity/position/scope/stream metadata rows. It requires an existing valid leading btree `source_position` index. It excludes canonical pulses using the owner-published immutable event ID, position and purpose. Missing index, a 201-row overflow or an operator row whose scope is unavailable in dedicated metadata becomes unknown, rather than triggering an expensive envelope scan. The company source index exists in migration 0121; the separately reviewed canonical 0134 migration adds the control/operator position index concurrently. Monitoring never creates that index or a new source authority. Actual current evidence/permissions/index availability remain production gates.

Each composed proof reports its named marker or retention cutoff, observation/acceptance/expiry time and exact offsets. Missing production evidence legitimately remains `NOT_ATTESTED`. Control retention/cutover tables do not contain a current PostgreSQL source marker: even a valid historical range and a caught-up Kafka group cannot prove that newer source events have reached Kafka. Every configured control scope therefore also emits `control-current:<id>` as `CONTROL_CURRENT_SOURCE_NOT_ATTESTED`. Aggregate `coverage:control-private` remains unknown until that owner evidence exists; historical range checks remain separately visible. No attestation, source marker or quarantine is created, extended or cleared by monitoring.

`inventorySha256` binds backup receipts to the operator-reviewed snapshot, including the backup owner's private configuration fingerprint. The monitor does not manufacture a matching fingerprint from partial data. At coverage cadence, a separate bounded read-only query observes the exact registry rows, PostgreSQL system/major identity and expected database OIDs. `fleet-inventory` compares canonical descriptors and reports added/missing/deactivated/reactivated/remapped bindings, metadata changes and database replacement. Cached observations keep their original time and expire. An unconfigured, denied, malformed or stale observation remains unknown. Refresh the reviewed boundary after a legitimate change; never alter it merely to silence a mismatch.

`backup` healthy requires a fresh canonical `CAPTURE_COMPLETE` receipt, matching configured snapshot hash, exact expected database/proof names, approved file coverage, captured security inputs and `remoteProof:OFFSITE_HASH_READBACK`. A local isolated fixture adapter cannot claim verified offsite backup. With a configured live boundary, the manifest's boundary and current observation must also match: changed inventory is critical and unobserved inventory is unknown. Without a configured live boundary, `backup` explicitly labels its scope `configured_snapshot` and `fleet-inventory` remains unknown. `restore` healthy additionally requires a fresh `RESTORE_VERIFIED` receipt linked to the actual manifest file SHA-256, exact verified databases, verified files and verified security. A missing or mismatched receipt is unknown/critical. Neither result claims an atomic cross-database recovery point or validates artifact contents afresh.

All numeric thresholds can be overridden through `thresholds`: `hostWarningPercent`, `hostCriticalPercent`, `containerWarningPercent`, `containerCriticalPercent`, `sustainedSeconds`, `walWarningBytes`, `walCriticalBytes`, `backupMaxAgeSeconds`, `restoreMaxAgeSeconds`, `heartbeatMaxAgeSeconds`, `coverageMaxAgeSeconds`. Default receipt ages are one day for capture and seven days for restore, heartbeat 180 seconds, marker 600 seconds. Overrides must be reviewed against cadence and recovery objectives.

## Local execution and shared connection observation

### Independent job controls

The protected configuration accepts optional `jobs` entries for exactly `postgres`, `host`, `containers`, `connectors`, `kafka`, `clickhouse`, `coverage` and `receipts`. Each entry requires boolean `enabled`; optional `reconciliationCron` is a five-field numeric **UTC** cron expression, and optional `maxAgeSeconds` is 60–86,400. Omitted entries preserve existing cadence. For example:

```json
{"jobs":{"coverage":{"enabled":true,"reconciliationCron":"*/10 * * * *","maxAgeSeconds":600},"clickhouse":{"enabled":false}}}
```

Lists, ranges and wildcard/range steps are supported; Sunday is 0 or 7. Macros, names, shell syntax, single-value steps, reversed/out-of-range fields and impossible calendars are rejected. DOM/DOW use traditional cron OR when both fields are restricted, otherwise AND. No local timezone or daylight-saving interpretation is involved. The existing one-minute timer is the admission clock: the current matching minute runs at most once, missed slots are skipped, and a cron does not create a new daemon or catch-up burst. Keep timer cadence no slower than the desired cron resolution.

Disabled families perform no family collection and report `MONITOR_JOB_DISABLED`, never healthy. Disabling the ClickHouse family also suppresses ClickHouse reads inside owner attestations. Coverage has independent PostgreSQL queries, so disabling `postgres` alone does not disable the `coverage` family. Explicit cron observations are cached until their maximum age, retaining original timestamps. Default cache ages are 120 seconds (routine families) and 600 seconds (coverage); change these only alongside reviewed freshness and alert objectives. An expired or absent scheduled sample is unknown, and a configuration change invalidates the cache. A failed scheduled collection does not reuse a prior successful sample. Cached data never refreshes the connection-budget observation timestamp or extends sustained-memory evidence.

For explicit cron schedules, sustained-pressure and CDC-feedback history connects consecutive valid observations only within `maxAgeSeconds`; default schedules retain their 180-second continuity bound. Set freshness to cover the intended observation interval and expected timer jitter (for example, a five-minute schedule with a 360-second maximum age). Longer schedules also delay detection until the next fresh observation. Expired, disabled or unknown observations, gaps beyond the bound, and configuration changes break alert continuity. Cached repeats never advance the alert clock. This evaluation reuses existing observations and adds no database queries, polling or processes.

Changing configuration affects the next one-shot invocation; it does not stop ClickHouse or business workers. A paused ClickHouse lifecycle and monitoring on/off are separate controls. Keep PostgreSQL/WAL, Kafka retention/lag and host disk checks active during a pause. Disabling them removes evidence, not load or backlog.

Print effective family rules and attempt limits without collection, Docker access or a database connection:

```sh
python3 /opt/hrms-monitor/check_runtime.py --mode infrastructure --config /etc/hrms-monitor/infrastructure.json --list-jobs
```

This reads and validates the protected local configuration only. See [job-inventory.md](job-inventory.md) for business maintenance, readiness, backup and browser refresh activity. These controls do not replace protocol heartbeats, row-level admission or delivery retries.

After privately preparing reviewed configuration, run once without installing a timer:

```sh
python3 /opt/hrms-monitor/check_runtime.py --mode infrastructure --config /etc/hrms-monitor/infrastructure.json
```

Exit codes are 0 healthy, 1 warning, 2 critical/unknown/configuration failure, and 3 an active explicit maintenance window. `maintenanceUntilUtc` must include a timezone and expire within 24 hours. Infrastructure collection still runs in maintenance and includes `maintenanceActive`; the window does not manufacture healthy checks. Review protected local results during maintenance and require the future receiver to honor only the explicit expiry.

The same PostgreSQL query emits `connectionObservation`, with `kind:hrms_connection_observation`, `version:1`, system identifier, UTC observation time, five server limits and ordinary client aggregates by database/role. Incomplete data or the wrong cluster produces `null` and an unknown check. To save only a complete capacity envelope atomically with mode `0600`:

```sh
python3 /opt/hrms-monitor/check_runtime.py --mode infrastructure --config /etc/hrms-monitor/infrastructure.json --connection-observation-output /opt/apps/hrms/operations/capacity/connection-observation.json
```

The capacity destination directory must already exist with private ownership/mode; no partial observation file is published. This explicit option is unnecessary for ordinary monitoring. A release/admission check must apply its own freshness, cluster and known-role validation before using an observation. The command above is a manual authorized operator run. Under the hardened unit, default exports must remain inside its state directory; exporting to the capacity directory from that unit requires a reviewed, narrowly scoped `ReadWritePaths=/opt/apps/hrms/operations/capacity` override. No such override is installed by this change.

## Heartbeat, transitions and external receiver gate

`state.json` atomically records the last completed run, current expected checks, bounded numeric samples, cadence cache and current transitions. It is mode `0600`, with one kernel lock covering collection/publication. State is capped at 256 KiB and retains only the current inventory; samples expire after seven days. Failure/status/code changes emit once, unchanged failures repeat at most hourly, and recovery emits once. The Python `StateStore.publish(..., receiver=callable)` interface is fake-testable; a receiver exception is a failure, not an acknowledged delivery. The CLI supplies no external receiver. Corrupt, oversized, symlinked or inadequately protected state is an explicit failed run.

`externalHeartbeatFile`, when configured, is a protected local receipt from the separately operated external agent: `{ "lastCompletedAt": 1795737600 }` uses UTC epoch seconds. An absent receipt remains `EXTERNAL_RECEIVER_NOT_CONFIGURED`; a stale/future receipt fails. A fresh receipt proves only an observed agent run, not delivery acknowledgement or independence of failure domain.

The existing `external` mode must execute from another failure domain. Its optional `heartbeatFile` names a protected copy of **the host monitor's** `state.json`; `heartbeatMaxAgeSeconds` defaults to 180. An existing independently reviewed agent must transfer/read the current host heartbeat and consume failed run statuses. A stale/missing host heartbeat fails even when HTTP availability endpoints return 200. This code does not add a transport, receiver destination or external schedule. A host monitor cannot detect its own host being down. Until the operator demonstrates remote missed-run detection plus acknowledged failure/recovery delivery, alerting remains `NOT_VERIFIED`.

## Verification and rollback

Focused source tests, with no outbound alerts or production connections:

```powershell
py -3 -m unittest discover -s scripts/tests -p test_infrastructure_monitor.py
py -3 -m unittest discover -s scripts/tests -p test_runtime_check.py
py -3 -m unittest discover -s scripts/tests -p test_owner_monitor_attestations.py
```

Native acceptance is explicitly opt-in: `py -3 scripts/tests/test_monitor_postgres_acceptance.py --run-native`. Ordinary test discovery skips it. It creates a uniquely named loopback-only native PostgreSQL 17 fixture, exercises the exact production SQL and actual owner schema/function/RLS contract, including registry admission/deactivation/remapping, database OID replacement and private accepted-proof/source-advance queries, then stops its owned server. It does not use `.env`, production DSNs, services or credentials; all inherited `PG*` environment variables are removed. Its initialization uses `--no-sync` only for disposable test storage; setup DDL may use a longer fixture-only deadline while routine SQL remains bounded at five seconds. Windows may require the approved native process permission route; a failed/blocked fixture is not passing acceptance. This test replaces Docker transport with the owned native `psql` transport, so it does not establish Linux Docker/cgroup, real Connect mTLS, broker CLI or ClickHouse runtime acceptance.

Before production activation, verify exact expected membership, tool/config/TLS paths, bounded fleet timing, no duplicate runner, state permissions, owner reader access, resource budgets, fresh complete receipts and the external alert gate in an approved window. Retain protected before/after metadata receipts. To roll back, stop only the newly activated monitor timer/unit and restore the reviewed previous templates/configuration. Retain state/receipts for diagnosis. Never reset offsets, delete slots, remove volumes, clear quarantine or reboot as a monitor response.
