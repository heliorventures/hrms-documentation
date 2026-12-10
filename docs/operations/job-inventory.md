# Background work and database load

This is a source inventory, not a measurement of current production load. A frequency is how often work is considered; a deadline is a maximum attempt time. Actual duration and query cost require measurements under representative load. Operational configuration contains no executable commands or arbitrary SQL.

## Configuration controls

| Owner | On/off and schedule | Inspection / activation |
| --- | --- | --- |
| Nine maintenance jobs | Deployment manifest `maintenancePolicy.jobs.<job>.enabled` and optional `reconciliationCron`; direct `KABIPAY_MAINTENANCE_POLICY_FILE` also supported | `kabipay-tenant-maintenance --list-maintenance-jobs`, no DB connection. Startup policy; a policy digest label changes only the maintenance service model on rollout. |
| Eight monitor families | Protected infrastructure JSON `jobs.<family>.enabled`, optional `reconciliationCron` and `maxAgeSeconds` | `check_runtime.py --mode infrastructure --config <protected-file> --list-jobs`, no collection. Effective on next one-shot run. |
| Backup capture | `BACKUP_SCHEDULE_ENABLED`, `BACKUP_SCHEDULE_REVIEWED`, `BACKUP_CRON`, `BACKUP_TIMEZONE`, `BACKUP_RUN_ON_STARTUP` | Strict booleans and numeric/calendar/TZ validation before initialization; backup-service activation remains separate. |
| ClickHouse and its dependents | Application manifest `clickhouseMode: "enabled"` or `"paused"`, plus owner lifecycle configuration | [Coordinated owner pause/resume](clickhouse-lifecycle.md), dry-run first; changing selection alone does not stop existing containers. |
| Background readiness and due discovery | Manifest `databaseLoad.dependencyProbeIntervalMs` and `maintenanceDiscoveryIntervalMs` | Bounded integer milliseconds; defaults 30,000 and 5,000. Compose pins the values; activation requires a reviewed rollout. |

Maintenance and monitor cron expressions use five numeric **UTC** fields. For example `*/5 * * * *` reconciles every five minutes. Backup cron uses its explicitly validated `BACKUP_TIMEZONE` (default `Asia/Kolkata`). Omitted maintenance/monitor overrides retain the defaults below. Event wakes and exact business deadlines can run enabled maintenance jobs before their fallback cron; disabled jobs preserve pending work. See [maintenance-policy.md](maintenance-policy.md) and [runtime-monitoring.md](runtime-monitoring.md) for exact grammar, examples and safety limits.

Monitoring results include per-family `durationMs` and original `observedAt`; cached results retain both rather than claiming another execution. Maintenance exposes server-clock `last_started_at` / `last_completed_at` in its durable state and fixed attempt/lease bounds. Source inspection alone cannot supply production execution durations.

## Infrastructure monitoring

The one-shot `hrms-runtime-check.timer` runs after 45 seconds at boot, then every 60 seconds, with up to five seconds of jitter. The unit deadline is 45 seconds; the collector deadline defaults to 35 seconds, individual external commands to five seconds. It does not repair or restart services.

| Work | Default cadence | What it observes | PostgreSQL impact |
| --- | --- | --- | --- |
| PostgreSQL availability and identity | 60 seconds | System identifier, databases, connection counts and limits | Read-only system metadata |
| Replication slots / WAL | Same PostgreSQL sample | Required slots, retained bytes, progress, invalidation | Read-only system metadata |
| Host memory and disk | 60 seconds | Available RAM and disk headroom | None |
| Container availability and memory | 60 seconds | Running state, restarts, cgroup memory | None |
| Connect task status and source binding | 60 seconds | Connector AND task status; configured source identity | Connect REST metadata |
| Kafka consumer lag and retained range | 60 seconds | Members, committed/start/end offsets per partition | None |
| ClickHouse tracked memory / checkpoints | 60 seconds | Numeric tracked memory and owner checkpoint metadata | ClickHouse metadata |
| Fleet registry boundary | 300 seconds | Active/inactive mappings, database OIDs, identity | Bounded read-only registry metadata |
| Organization and private owner coverage | 300 seconds | Persisted source markers, cutovers and projection evidence | Bounded metadata queries; five-second SQL limit |
| Backup / restore receipt age | 60 seconds | Protected local receipts and exact expected coverage | None; does not execute a backup or restore |
| External heartbeat receipt | 60 seconds | Missing external monitoring evidence | None |
| Repeated unresolved alert transition | 3,600 seconds | Local failure/recovery transition state | None; external receiver still requires activation and acknowledgement |

Coverage queries cache observations with their original times. Missing, expired or denied evidence remains unknown. Streaming feedback and a running connector do not establish that business projections have caught up. See [runtime-monitoring.md](runtime-monitoring.md).

## Business maintenance

The daemon discovers indexed durable due rows every 5,000 ms by default (`KABIPAY_TENANT_MAINTENANCE_POLL_MS`, 250–5,000 ms). This is not a full domain sweep. Up to four jobs run globally, at most two per company; each attempt has a 35-second deadline and a 45-second fenced lease. Failed transient attempts back off from five to 300 seconds; permanent faults remain held. Source transactions wake only their owning jobs. Paging continues without waiting for the full reconciliation interval. A due row, including an event wake, is picked up on a discovery pass; five seconds is not a completion guarantee under load.

| Job | Default fallback reconciliation | Candidate bound per attempt |
| --- | --- | --- |
| Offboarding | 5 seconds; next business date also considered | 100 separations |
| Attendance | 60 seconds; known window deadlines considered | 50 attendance rows |
| Surveys | 5 seconds; open/close deadlines considered | 100 surveys |
| Celebrations / automated notification | 60 seconds; delivery time considered | 50 employees |
| Performance cycles | 900 seconds; business midnight considered | 25 programs |
| Performance stage deadlines | 900 seconds; business midnight considered | 50 deadline candidates |
| Company upload expiry | 900 seconds; expiry considered | 25 stages |
| Video upload expiry | 900 seconds; expiry/grace considered | 25 stages |
| Private file cleanup | 60 seconds; retry/stale claim deadline considered | 25 tasks |

Celebration fallback additionally honors `KABIPAY_NOTIFICATION_SWEEP_SECONDS` (60–3,600). Durable schedule rows retain generations, continuations, holds and outcomes across restarts. This does not guarantee completion within five seconds under saturation.

## Other recurring activity

| Work | Default / control | Bound / implication |
| --- | --- | --- |
| Service database readiness and registration check | `KABIPAY_DEPENDENCY_PROBE_INTERVAL_MS=30000` | Operation timeout 3,000 ms; ping plus registration reads per process. Detection can take a probe interval plus operation timeout. Admission and source identity checks before work remain. |
| Application Docker liveness | 15 seconds | Three-second timeout; process health, separate from database readiness |
| ClickHouse Docker readiness | 60 seconds | Five-second timeout; trusted TLS ping, no PostgreSQL reads |
| Kafka Docker readiness | 60 seconds | 15-second timeout; broker metadata, no PostgreSQL reads |
| Fleet backup | `BACKUP_CRON=0 2 * * *`, `BACKUP_TIMEZONE=Asia/Kolkata` | Disabled by default; requires reviewed schedule flag. Default capture deadline 3,600 seconds; serial dump uses up to two source connections. |
| Notification dropdown count | 60 seconds while visible; refresh on visible return/focus | Hidden tabs issue no count polls; overlapping requests are coalesced. Explicit preview and mark-read retain their contracts. |
| Organization workspace revalidation | 60 seconds while visible; visible focus/return | Browser API reads multiply with active sessions |
| Kafka / CDC transport | Event-driven, continuous | Protocol heartbeats, polls and bounded delivery retry timers are not business cron jobs. Disabling them breaks liveness/recovery contracts. |

## Remaining load work

1. Use the [bounded query profiler](postgres-query-profile.md) for existing numeric statistics around morning traffic. Index, query and global PostgreSQL settings need measured evidence and privately reviewed plans. Missing extension or continuity evidence stays unverified; the tool installs nothing.
2. Complete the [whole-host connection budget](postgres-connection-budget.md), including non-HRMS callers, CDC SQL and replication, backups and recovery overlap. Existing pools have zero minimum connections and close idle sessions; current low usage alone cannot certify tenant growth.
3. Activate the reviewed cadence and visible-tab controls, then compare representative query counts, latency, readiness detection, job backlog and CPU. Source defaults reduce scheduled check frequency; they do not establish a percentage reduction in total database load. No application authorization or binding validation is removed.
4. Activate and acknowledge external alerts, complete production backup coverage/offsite readback and perform an isolated PostgreSQL-major-matched restore. Local fixture success is separate evidence.
5. Tune domain reconciliation independently after observing candidate counts, lease failures and backlog. Do not silence failed jobs or clear holds to reduce error logs.

For a release manifest, optional `databaseLoad` accepts only integer `dependencyProbeIntervalMs` (250–300,000) and `maintenanceDiscoveryIntervalMs` (250–5,000). Omitted fields use 30,000/5,000. Faster values intentionally increase checks. Standalone binaries support the corresponding environment variables; Compose environment values take precedence over env files. Liveness and startup retry/backoff remain separate. Per-job enabled/UTC-cron controls remain in `maintenancePolicy`; exact deadlines, pending pages and event wakes take precedence over fallback reconciliation.

## Kafka's role

PostgreSQL owns transactional business state and committed outbox events. Debezium reads committed PostgreSQL WAL into retained Kafka topics. Separate consumers use those events for inbox projections, business/reporting/control history, private audit and outgoing delivery. ClickHouse stores history/reporting accepted by those consumers; it is not the source transaction database.

Kafka supplies durable fan-out, independent consumer progress, retries and replay/backpressure when a downstream component is unavailable. It is not a replacement for database transactions or a general cron scheduler. Removing it would require replacing these durability and delivery contracts. Tenant-specific Connect/proxy credentials and worker boundaries are an isolation choice; worker consolidation is a separate migration and offset-preservation design.

Kafka retention is finite. Pausing ClickHouse-dependent consumers creates backlog and can delay outgoing delivery. PostgreSQL CDC must continue to drain WAL, while broker disk/retention and consumer offsets remain monitored. Resume must establish that required committed offsets are still retained; resetting offsets or recreating slots is not recovery.
