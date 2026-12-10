# Maintenance reconciliation policy

`kabipay-tenant-maintenance` keeps source event wakes, exact domain deadlines,
lease fencing, bounded retries and permanent holds. Operators can change the
fallback reconciliation cadence or disable an individual known job with a
startup-only JSON file. This does not provide an arbitrary SQL or command runner.

Set `KABIPAY_MAINTENANCE_POLICY_FILE` to an owner-managed regular JSON file:

The application renderer also accepts this object as `maintenancePolicy` in the
operator deployment manifest. It generates checksummed
`config/maintenance-policy.json` and mounts it read-only only into
`shared-maintenance` at `/run/maintenance/policy.json`. The default generated
policy has no overrides. It contains no credentials or tenant mappings. The
renderer validates known fields and numeric grammar; the daemon performs full
calendar validation before database connection, including the mandatory release
preflight. Review and deploy a new manifest to change those controls. Direct
operator mounts remain available for independently managed deployments.
The generated maintenance service includes the exact policy SHA-256 as a Compose
label. A policy-only application rollout therefore changes that service model,
requiring recreation even with the same image tag; this also refreshes the
single-file bind after atomic release installation. Rendering/uploading without
application startup does not activate new policy. Independently managed mounts
still require an explicit controlled maintenance-service recreation.

```json
{
  "version": 1,
  "jobs": {
    "attendance": { "enabled": true, "reconciliationCron": "*/5 * * * *" },
    "surveys": { "enabled": false }
  }
}
```

Omitting the environment variable preserves existing behavior. Omitted job
entries stay enabled with their existing interval. An entry requires a boolean
`enabled`; `reconciliationCron` is optional and must be a string when present.
Unknown fields/jobs, duplicate entries, unsupported versions, invalid JSON and
invalid cron fail startup before database connection or work admission. The
file is limited to 65,536 bytes. Do not put credentials in this policy.

Keep the file and parent directory under operator control, mount the file
read-only into the maintenance container, and prevent runtime/application users
from replacing it. On Unix, group/world writable files and symlinks are rejected;
use mode `0600` or a narrowly scoped read-only group with mode `0640`. On Windows,
apply equivalent restrictive ACLs; the program does not inspect Windows ACLs.
Recreate the maintenance service in an approved maintenance window after a
reviewed policy change. There is no hot reload.

| Job | Default reconciliation |
| --- | --- |
| `offboarding` | 5 seconds |
| `attendance` | 60 seconds |
| `surveys` | 5 seconds |
| `celebrations` | `KABIPAY_NOTIFICATION_SWEEP_SECONDS`, default 60 seconds, range 60–3600 |
| `performance_cycles` | 900 seconds |
| `performance_deadlines` | 900 seconds |
| `company_upload_expiry` | 900 seconds |
| `video_upload_expiry` | 900 seconds |
| `private_file_cleanup` | 60 seconds |

## Cron semantics and scheduling priority

Cron uses UTC and exactly five numeric fields: minute (0–59), hour (0–23),
day of month (1–31), month (1–12), day of week (0–7, Sunday 0 or 7). Lists,
ascending ranges and positive steps over `*` or ranges are accepted, for example
`5,20-40/10 9-17/2 * * 1-5`. A step cannot exceed the field's size. Single-value
steps (`5/10`), names, macros, seconds, negative values, shell syntax and
impossible calendars are rejected. Expressions are limited to 256 bytes.

Traditional cron day rules apply: if neither day field starts with `*`, matching
either day of month or day of week admits that calendar day; otherwise both
fields must match. For example `0 0 31 2 *` is impossible and rejected, while
`0 0 31 2 1` runs on Mondays in February. `0 0 29 2 *` supports leap years.

After a successful completed reconciliation, the next cron minute strictly
after completion replaces only the fallback interval. The database admission
clock plus monotonic elapsed work supplies the clock reference. Exact domain
deadlines can run earlier. A source wake arriving during work stays due;
continuation pages and bounded batches remain prompt. Retries retain their
5–300 second backoff and permanent holds remain sticky. Successful completion
and outcome remain persisted in the existing schedule row. Missed cron slots
are not replayed: overdue work receives one admission, then its next future slot.
Restart preserves persisted due times, retries, leases and holds.

Disabled jobs are excluded from both discovery and claim selection before
ordering or the claim limit. They cannot starve enabled jobs, resolve a domain
connection, load domain entitlements, or perform domain work. Existing wakes,
continuations, leases and holds remain unchanged. Re-enabling resumes persisted
overdue work; it does not clear holds. Disabling a job delays its business work,
including deadline processing or cleanup, until it is enabled again.

## Read-only validation and inventory

Run the deployed executable with the same policy mount and relevant cadence
environment:

```powershell
kabipay-tenant-maintenance --list-maintenance-jobs
```

This validates the policy and prints all nine effective jobs with enabled state,
cron/default interval, UTC timezone and fixed bounds. It runs before source
configuration, DSN handling and PostgreSQL connection. It does not print file
paths, database/environment secrets, or execute maintenance. Bounds include
250–5000 ms polling (default 5000), a 35-second execution timeout, 45-second
lease, four global tasks and two per company. This command proves local
configuration validity; operational acceptance still requires deployment and
runtime observation in an approved window.
