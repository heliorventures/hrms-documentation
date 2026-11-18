# Service liveness and database recovery

## Health contract

| Endpoint | Meaning | Database unavailable |
| --- | --- | --- |
| `/livez` | HTTP process responds | 200 |
| `/readyz` | Initialized and required dependencies validated | 503 |
| `/healthz` | Operational readiness alias | 503 |

Docker health definitions use `/livez`. Public Caddy health and Gateway upstream checks keep `/healthz`, so unavailable business service is still visible. The existing public routes do not expose separate liveness endpoints. Docker marks failed health checks unhealthy; its restart policy acts on process exit, rather than restarting an unhealthy container by itself. Check any external autoheal tooling separately before rollout.

Rust listeners bind before remote connection initialization. Shared subgraphs, Auth, Employee, Notification and Organization retain the listener during classified transport/capacity failures. Tenant Maintenance uses the same retry policy in daemon mode, without adding an HTTP port; explicit operator commands remain fail-fast. This does not change the separate Node Kafka/ClickHouse worker lifecycle.

Business requests return controlled 503 responses until ready. Background checks reuse the existing metadata pool and revalidate company registration. Authentication, TLS, schema and tenant-binding failures are fatal, never bypassed. Existing company pools reconnect through SQLx; readiness is a metadata dependency signal, not an assertion that every company or every external service is healthy. A company-specific failure still fails its request closed.

Gateway validates all required schemas before publishing its handler. During a dependency outage it keeps process health, gates business traffic, and rediscovers the complete schema before becoming ready. Production partial schemas remain forbidden. It never retries a submitted business mutation.

Payroll and Employee workers are initialized once. Readiness pauses new sweeps; in-flight transactions and existing claim/lease fencing retain their current behavior. A failed request or uncertain mutation is not automatically replayed by this lifecycle layer.

## Configuration

| Setting | Default ms | Minimum ms |
| --- | ---: | ---: |
| `KABIPAY_DEPENDENCY_RETRY_INITIAL_MS` | 500 | 100 |
| `KABIPAY_DEPENDENCY_RETRY_MAX_MS` | 30000 | 100 |
| `KABIPAY_DEPENDENCY_PROBE_INTERVAL_MS` | 5000 | 250 |
| `KABIPAY_DEPENDENCY_TIMEOUT_MS` | 3000 | 100 |

All values must be integers at most 300000; initial retry must not exceed maximum. Startup retries use exponential backoff with jitter. Readiness probes are serialized and bounded; health requests read cached state rather than opening database connections. Allow enough operation timeout for registration validation of the configured company count. A transient outage can remain undetected for up to the probe interval plus timeout; health is not a transaction guarantee.

`kabipay-health --port PORT` checks only loopback `/livez`, with a two-second timeout and no credentials or environment-derived URL. The service Dockerfile already packages workspace `kabipay-*` binaries. Rendered health definitions require the new service and Gateway images together; do not apply them to older images lacking these endpoints/binary.

## Boot checks and external monitoring

Prepared files are in `scripts/operations/`. They are templates, not installed automation.

1. Independently verify the existing PostgreSQL container, data path, restart policy and cluster system identifier. Populate `host.example.json` with reviewed values; install scripts/configuration as root-owned files. The database checker uses the local Docker socket and a read-only SQL transaction. Docker socket access is privileged; only trusted operators may modify its script/configuration.
2. Review/install the service and timer on the VPS. They run a read-only check after boot and every minute. They do not start, recreate or restart anything. Exit 0 means healthy, 2 unavailable/error, 3 maintenance. Configure the operator's monitoring agent to alert on failure and missed runs. These templates alone do not deliver alerts.
3. Run `check_runtime.py --mode external --config external.json` on an independent host. Check every live company's `/healthz` and tenant lookup using HTTPS. Monitor the checker's heartbeat as well as failures so a dead VPS or dead monitoring process is detected. No login credentials are required and response bodies are not exported.
4. An optional `maintenanceUntilUtc` ISO UTC timestamp suppresses checks for at most 24 hours. Set a short, explicit expiry; remove it after maintenance. Do not use an unbounded maintenance switch.
5. Preserve Docker events, the previous boot's system journal and operator command/audit records centrally. Before changing PostgreSQL stop timeout or restart policy, inspect its actual shutdown behavior and deliberate-maintenance workflow. The observed instance already had `unless-stopped`; merely setting that policy again does not explain or fix the incident.

The incident records support a host reboot and stopped PostgreSQL; they do not identify who initiated the reboot or why PostgreSQL remained stopped. Do not present either as established root cause.

## Verification and rollout

Gateway tests exercise a real listener, schema discovery failure, repeated dependency loss/recovery, cancellation and fatal failures. Common Rust tests cover readiness gating, typed transport/security classification and retries. `scripts/rehearse-service-recovery.py` owns a synthetic loopback PostgreSQL cluster and exercises startup without PostgreSQL and repeated loss/return with one Rust process. It never reads dotenv or connects to production.

Run affected binary compilation and focused tests before release. Review the complete shared-subgraph caller inventory because changing common startup affects more than Payroll. Production image preparation, serial rollout and host monitoring installation need an exact reviewed scope. A real VPS reboot/failover rehearsal requires a maintenance window and is not proved by local tests.

On one VPS, PostgreSQL or host unavailability still prevents database-dependent business operations. This design prevents avoidable process restart cascades and supports recovery; database high availability requires separately designed replication/failover and independent infrastructure.
