# Whole-host PostgreSQL connection admission

The application renderer writes `connection-requirements.json` and pins the maxima used by all 28 PostgreSQL application processes. This is an application inventory, not a host capacity certificate. The shared-service arithmetic in `databasePools.applicationBudget` remains a preliminary renderer check. A release that starts applications also requires a complete, fresh host budget and the maintenance schedule capability check.

## Prepare the protected plan

Generate a template from the rendered release with the installed Node executable:

```powershell
node scripts/deploy/connection-budget.mjs --template <render-directory>
```

Review it privately and install it as `/opt/apps/hrms/operations/capacity/connection-budget.json`. Use an existing operator-owned directory with mode `0700` and files with mode `0600`. The release upload allowlist deliberately excludes this directory. Do not put connection strings, passwords, or keys in the plan.

Replace the template metadata database name and verify every company UUID/database mapping. Replace the system identifier with the observed PostgreSQL system identifier. Keep each generated application process, replica count and per-database pool maximum exactly as rendered. Inventory every additional caller: Finance, RMS, operator services, migration tools, monitoring, backup, CDC SQL sessions, and temporarily overlapping processes. A currently idle or lazy pool still contributes its configured maximum. The template is deliberately `inventoryComplete: false`; it cannot admit a release until the inventory is reviewed.

Every protected process pool is `{database,role,max}`. `knownClientRoles` must contain all declared and observed roles, but a role-name allowlist alone does not allocate capacity. Actual observations must fit their database/role allocation, so an RMS caller cannot borrow the idle HRMS pool allowance. Processes sharing the same PostgreSQL role/database share an observable allocation; aggregate their true maxima because session counts cannot distinguish them.

Model additional callers in `processes`, not just in the role allowlist. Reserve ordinary connections for administration and deployment overlap. `reserves.clients` explicitly allocates `{database,role,max}` entries whose sum must equal `administration + rollout`. The rollout reserve must cover the same database/role footprint as a complete shared-maintenance verifier process, including its metadata pool and all company pools. Count additional concurrent deploy tools or old/new process overlap explicitly when applicable.

An explicit `database: "*"` allocation is available for a reviewed role whose maximum is shared across databases, such as a sequential backup or administrator. Observations across all databases consume that single cap. A role cannot mix wildcard and exact database allocations. Generated application pools always remain bound to the exact configured databases; a wildcard cannot replace them.

Count replication separately: `senders` plus `reconnectSenders` must fit `max_wal_senders`; `slots` plus `temporarySlots` must fit `max_replication_slots`. CDC also opens ordinary SQL sessions: include those in the ordinary inventory as well. Do not increase PostgreSQL limits solely to make the arithmetic pass; assess host RAM, query workload and measured connection usage first.

## Collect and check

The runtime monitor exports the fixed `hrms_connection_observation` envelope using `--connection-observation-output /opt/apps/hrms/operations/capacity/connection-observation.json`. Use its documented read-only PostgreSQL service and protected configuration. The output directory must already exist. The hardened default monitoring unit can write only its state directory; exporting to this capacity directory requires a reviewed, narrow `ReadWritePaths` override or a manual operator run. Do not weaken the unit to allow the entire application tree.

The observation contains the cluster identity, server limits, timestamp and grouped client counts, without SQL text or connection strings. Review unknown roles before adding them. Run admission locally against saved metadata, or on the release host:

```powershell
node scripts/deploy/connection-budget.mjs --config <private-plan-json> --observation <observation-json>
node scripts/deploy/connection-budget.mjs --check-release <application-directory>
```

The first form takes the inner `plan` object from the protected release envelope. The release form reads the envelope and compares it with the actual active Compose model and generated requirements. An observation older than 15 minutes, from another cluster, or more than five seconds in the future is rejected. Missing files, changed company scope, unreviewed callers, unknown database executables, incompatible pool knobs and exceeded limits block startup. A fitting plan does not establish memory capacity or production peak-load performance.

Recalculate before adding a tenant, replica, application caller or pool override, and after changing PostgreSQL limits. Capture representative morning activity; a single low current connection count cannot establish a safe maximum. Record both the planned maximum and the observed peak without exporting employee data.

The existing Rust metadata/company pools use zero minimum connections and a 60-second idle timeout. Rendered pool maxima remain pinned and represented in the budget; slower readiness/discovery changes frequency, not capacity. Do not lower pool maxima blindly: watch acquire waits and business latency. The [numeric query profiler](postgres-query-profile.md) can add bounded query-cost evidence without exporting SQL text or changing the server. It does not replace the complete caller inventory, fresh admission observation, or RAM assessment.

## Deployment order

Apply and verify additive migration `0133_maintenance_schedules` and its exact runtime grants before deploying the new scheduler image. The release runs `--verify-maintenance-schedules` across the configured companies and fails before application startup if enrollment, trigger authority or grants are missing. This mode reads capability metadata; it does not enroll, claim or wake jobs.

Refresh the host observation immediately before the release. If a prerequisite check fails, resolve that prerequisite and collect fresh evidence before retrying. Keep the additive schedule schema/triggers during an application rollback so older writers continue recording wakes; follow the scheduler runbook for reactivation and destructive rollback restrictions. Email remains controlled by its separate disabled configuration.
