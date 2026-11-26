# Infrastructure and automated notification rollout

This procedure deploys bounded ClickHouse/Kafka infrastructure and corrects the
existing maintenance occurrence privilege contract. It does not consolidate
tenant workers, reset CDC state, enable email delivery or diagnose a host reboot.
Production activation requires an approved maintenance window and pinned artifacts.

## Notification correction

The scheduled producer uses `hrms_company_maintenance`. Its occurrence INSERT
requires SELECT on `id` (RETURNING) and the five ON CONFLICT key columns:
`tenant_id`, `event_type`, `employee_id`, `event_date`, `recipient_user_id`.
INSERT alone does not satisfy these reads. The permanent future-policy contract
now covers the actual caller. PostgreSQL documents this requirement in
[INSERT privileges](https://www.postgresql.org/docs/16/sql-insert.html).

Existing databases receive only these SELECT grants, preserving existing INSERT
rights. No table-wide read, marker UPDATE/DELETE, unrelated role, admission,
credential or business-row change is included. Use the dedicated
`hrms-database/provisioning/runtime-grants/notification_operator.py`; the general
admission-closing operator is not this online correction's execution path.

Run from that directory as the existing authorized root operator on the Docker
host. Create a new root-owned mode-0700 receipt directory. Supply the observed
PostgreSQL system ID and exact company database/schema; do not infer UUID aliases.
The following are templates, with operator-reviewed values substituted:

```sh
python3 notification_operator.py prepare --system-id "$SYSTEM_ID" --database "$DATABASE" --schema "$SCHEMA" --output "$PLAN"
python3 notification_operator.py apply --plan "$PLAN" --expected-sha256 "$REVIEWED_PLAN_SHA256" --output "$NEW_RECEIPT" --maintenance-window
python3 notification_operator.py verify --plan "$PLAN" --expected-sha256 "$REVIEWED_PLAN_SHA256" --output "$NEW_VERIFY_RECEIPT"
```

Prepare is read-only SQL and creates a private plan. Review its target, exact
rights and hash before apply. Apply binds the captured catalog, role restrictions
and exact cluster/database/schema, uses bounded locks/statements, and verifies
the result. Apply/verify create an intent file and a separate `.result.json`.
No existing file is overwritten. A stale baseline stops the transaction.

An uncertain transport or receipt result requires `verify`, not an automatic
apply retry. If current state differs, prepare and review a new plan. The tool
never closes database admission, starts applications or retries a grant write.
After all selected company readbacks pass, replace only the maintenance service.

## Worker behavior

`KABIPAY_NOTIFICATION_SWEEP_SECONDS` defaults to 60 and accepts decimal values
60..3600. Set it in the existing maintenance environment or a reviewed explicit
service override; its absence uses 60. Other maintenance jobs keep their existing
schedules. No extra cron/container is introduced.

The cadence is tracked per active company, from completion. Before today's
configured delivery time, the next attempt is bounded by the observed delivery
deadline, so an hourly cadence does not defer a 23:30 delivery past midnight.
This is eligibility scheduling, not a promise of exact-time delivery: the outer
loop, database latency and other work can still delay execution. No historical
catch-up is introduced.

Transient failures back off from the configured cadence up to the greater of
900 seconds and that cadence. Typed permission/schema/authentication faults hold
only the affected company's celebration sweep. Repair permissions first, then
restart/recreate the maintenance worker to clear its hold. Removal from and
re-entry to the active-company set also discards in-memory state. A successful
sweep resets transient backoff. Existing transactional occurrence uniqueness
continues to prevent duplicate delivery and rolls back the unused notification.

Build a reviewed backend image and record its immutable image ID. This source
branch can contain other committed features: check its schema/grant compatibility
with production, including disabled email prerequisites, before image replacement.
Do not deploy unrelated application services or initialize new features implicitly.
Retain the previous maintenance image, complete Compose configuration and mounts.

## Infrastructure sequence

1. Record the current container IDs, images, Compose projects, service names,
   working directories, every override/environment file, storage/network bindings
   and current connector task/source progress. Preserve secrets privately.
2. Use the capacity check in `hrms-kafka/DEPLOYMENT.md` with actual resolved limits
   and an explicit reserve for PostgreSQL, other applications and the OS. Defaults
   do not override later Compose files; review and deliberately reconcile old
   limits/heap overrides before recreation. Current low usage is not peak proof.
3. Stage reviewed source/configuration and build the readiness-gated Connect
   image once. Pin its image ID. Bind the new source host/database/IP to existing
   connector/network values; preserve groups, topics, slots, publications, TLS,
   ACLs and offsets. Reuse the actual existing project and service identity.
4. Stage ClickHouse resource/user/health files and trusted health CA. Preserve
   the existing TLS/server configuration and business storage. Keep diagnostics
   `off` during observation, including any existing diagnostic-off override.
5. In the approved window, recreate only ClickHouse and verify TLS/readiness and
   resource settings. Recreate only Kafka and verify broker TLS/API health.
   Recreate company/control Connect workers sequentially, checking each actual
   task and source progress before continuing. A restart alone does not install
   new mounts, image or container resource limits.
6. Use only the reviewed failed-task recovery command if recovery remains needed.
   A connector-level RUNNING status is insufficient. Never delete/recreate a
   connector, slot, topic or offset to make its health green. No volumes/orphans
   are removed by this rollout.

The owner projects contain exact build/Compose/recovery command templates:
`hrms-clickhouse/README.md` and `hrms-kafka/DEPLOYMENT.md`. Render/validate the
complete production composition privately before approval; never paste resolved
environment configuration into chat or public artifacts.

## Acceptance and recovery

Require exact grant verification for every selected company, expected maintenance
image/mounts/configuration, no new celebration permission failures, and successful
eligible-event processing without duplicate occurrences. Confirm actual source
task health/progress, broker access and business history/report freshness.
Observe memory, CPU, restart counts, database connections and application latency
through morning access over the next two days. Keep warning/error output enabled.

Stop on an ambiguous Docker/SQL result and read back the current state before
continuing. Roll back images/configuration only after compatibility review,
retaining existing storage and CDC state. Do not broadly revoke the additive
column correction or reverse business transactions as a rollback. These changes
do not establish why the VPS rebooted or guarantee that it cannot recur.

Deployment checks must compare effective values using the pinned server's
semantics: ClickHouse reports its calculated memory cap when the configured
value is zero. Reuse an existing trusted CA filename inside a read-only secrets
mount instead of adding a missing nested target. Normalize Docker's nanosecond
UTC start timestamps before comparing them with Kafka's millisecond status
timestamps; round the start upward so older status records cannot pass freshness.
For source liveness, observe new feedback or confirmed-position advancement on
the same correctly bound streaming WAL sender. Do not compare the client's
`reply_time` with server wall time; JDBC 42.7.7 sends an incorrect absolute value.
This is connection-health evidence, distinct from business checkpoint freshness.
After an approved single-broker restart, require bounded recovery and stable
active groups for the identified consumer workers while keeping API/UI,
database, ingress and history query-service stability checks strict.
