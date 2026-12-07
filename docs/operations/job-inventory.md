# Background work and database load

This is a source inventory, not a measurement of current production load. A frequency is how often work is considered; a deadline is a maximum attempt time. Actual duration and query cost require measurements under representative load. Operational configuration contains no executable commands or arbitrary SQL.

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

The daemon discovers indexed durable due rows every 1,000 ms by default (`KABIPAY_TENANT_MAINTENANCE_POLL_MS`, 250–5,000 ms). This is not a full domain sweep. Up to four jobs run globally, at most two per company; each attempt has a 35-second deadline and a 45-second fenced lease. Failed transient attempts back off from five to 300 seconds; permanent faults remain held. Source transactions wake only their owning jobs. Paging continues without waiting for the full reconciliation interval.

| Job | Default fallback reconciliation | Candidate bound per attempt |
| --- | --- | --- |
| Offboarding | 5 seconds; next business date also considered | 100 separations |
| Attendance | 60 seconds; known window deadlines considered | 50 attendance rows |
| Surveys | 5 seconds; open/close deadlines considered | 100 surveys |
| Celebrations / automated notification | 60 seconds; delivery time considered | 50 employees |
| Performance cycles | 300 seconds; business midnight considered | 25 programs |
| Performance stage deadlines | 300 seconds; business midnight considered | 50 deadline candidates |
| Company upload expiry | 300 seconds; expiry considered | 25 stages |
| Video upload expiry | 300 seconds; expiry/grace considered | 25 stages |
| Private file cleanup | 60 seconds; retry/stale claim deadline considered | 25 tasks |

Celebration fallback additionally honors `KABIPAY_NOTIFICATION_SWEEP_SECONDS` (60–3,600). Durable schedule rows retain generations, continuations, holds and outcomes across restarts. This does not guarantee completion within five seconds under saturation.

## Other recurring activity

| Work | Default / control | Bound / implication |
| --- | --- | --- |
| Service database readiness and registration check | `KABIPAY_DEPENDENCY_PROBE_INTERVAL_MS=5000` | Operation timeout 3,000 ms; ping plus registration reads per process. Increasing cadence reduces idle traffic but delays readiness changes. |
| Application Docker liveness | 15 seconds | Three-second timeout; process health, separate from database readiness |
| ClickHouse Docker readiness | 60 seconds | Five-second timeout; trusted TLS ping, no PostgreSQL reads |
| Kafka Docker readiness | 60 seconds | 15-second timeout; broker metadata, no PostgreSQL reads |
| Fleet backup | `BACKUP_CRON=0 2 * * *`, `BACKUP_TIMEZONE=Asia/Kolkata` | Disabled by default; requires reviewed schedule flag. Default capture deadline 3,600 seconds; serial dump uses up to two source connections. |
| Notification dropdown count | 60 seconds while mounted | Browser API reads multiply with active sessions |
| Organization workspace revalidation | 60 seconds while mounted | Browser API reads multiply with active sessions |
| Kafka / CDC transport | Event-driven, continuous | Protocol heartbeats, polls and bounded delivery retry timers are not business cron jobs. Disabling them breaks liveness/recovery contracts. |

## Remaining load work

1. Measure PostgreSQL query totals, latency and plans under morning traffic before changing pool sizes or global limits. The whole-host connection budget must include all non-HRMS callers, CDC, backups and recovery reserves; application pools alone do not certify capacity.
2. Review the five-second readiness/registration fan-out and configure a slower reviewed interval where its detection latency is acceptable. Preserve admission and identity validation before work.
3. Review browser polling by active session count; a one-minute refresh is not one query per server. Event-driven invalidation or caching needs authorization/tenant freshness tests.
4. Activate and acknowledge external alerts, complete production backup coverage/offsite readback and perform an isolated PostgreSQL-major-matched restore. Local fixture success is separate evidence.
5. Tune domain reconciliation independently after observing candidate counts, lease failures and backlog. Do not silence failed jobs or clear holds to reduce error logs.

## Kafka's role

PostgreSQL owns transactional business state and committed outbox events. Debezium reads committed PostgreSQL WAL into retained Kafka topics. Separate consumers use those events for inbox projections, business/reporting/control history, private audit and outgoing delivery. ClickHouse stores history/reporting accepted by those consumers; it is not the source transaction database.

Kafka supplies durable fan-out, independent consumer progress, retries and replay/backpressure when a downstream component is unavailable. It is not a replacement for database transactions or a general cron scheduler. Removing it would require replacing these durability and delivery contracts. Tenant-specific Connect/proxy credentials and worker boundaries are an isolation choice; worker consolidation is a separate migration and offset-preservation design.

Kafka retention is finite. Pausing ClickHouse-dependent consumers creates backlog and can delay outgoing delivery. PostgreSQL CDC must continue to drain WAL, while broker disk/retention and consumer offsets remain monitored. Resume must establish that required committed offsets are still retained; resetting offsets or recreating slots is not recovery.
