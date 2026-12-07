# VPS fleet backups and isolated restore

The independent runner captures the exact operator inventory serially. It does not start with normal application deployment. Installation and building do not authorize schedule activation, source write fences or a production restore.

`CAPTURE_COMPLETE` means every inventoried database, password-free role/security dependency and approved file snapshot passed capture plus remote hash readback at the recorded inventory boundary. `RESTORE_VERIFIED` is a separate immutable receipt, bound to the exact manifest SHA-256, written only after an actual isolated PostgreSQL restore and verification. Neither status proves Kafka/ClickHouse history recovery or cross-database atomicity. A company admitted after the boundary makes current fleet coverage pending until captured.

## Proposed policy and budgets

Daily 02:00 Asia/Kolkata and 30 days are proposed defaults, not a guaranteed RPO. Measure capture time, storage, recovery time and required RPO before activation. One source snapshot keeper and one dump connection are the serial maximum: two ordinary source slots. The whole capture/restore command has a configurable deadline; SQL/lock waits and remote retries are bounded. Compose limits the runner to 0.5 CPU, 512 MiB, 64 processes and rotating Docker logs. No additional permanent service is introduced.

Scheduling defaults inactive. Existing runner/timer/cron schedules and shared backup prefixes must be reviewed before enabling `BACKUP_SCHEDULE_ENABLED=true` and `BACKUP_SCHEDULE_REVIEWED=true`. These are explicit operator attestations; the container cannot inspect host-wide timers. Run overlap fails visibly instead of returning success. Startup capture stays disabled by default.

## Prepare and install without activation

The installer uploads source and optionally the independent Compose file; it never reads or uploads local production secrets, starts containers or activates schedules:

```powershell
.\scripts\install-backup-runner.ps1 -VpsHost <reviewed-host> -VpsUser deploy -SyncCompose
```

It prepares `/opt/apps/hrms/backup-runner`, `backups`, `images`, `env` and `backup-protected`. Existing platform Compose and historical backup paths are retained. Do not enable a second runner while another runner applies retention.

Create the protected inventory, libpq passfile/TLS inputs, recovery keys, rclone configuration and storage-snapshot evidence on the operator-controlled host. Mount them read-only beneath `/backup/protected`; use `0600` for files and `0700` for directories. Real inventories and recovery artifacts contain private operational data and are excluded from shared commits. No credentials belong in command arguments, receipts or chat. The installer only copies program source; it does not generate tenant mappings or credentials.

Dedicated `env/backup.env` contains schedule/configuration references:

```env
BACKUP_ENABLED=true
BACKUP_MODE=fleet
BACKUP_INVENTORY_FILE=/backup/protected/inventory.json
BACKUP_POSTGRES_MAJOR=16
BACKUP_SCHEDULE_ENABLED=false
BACKUP_SCHEDULE_REVIEWED=false
BACKUP_CRON=0 2 * * *
BACKUP_TIMEZONE=Asia/Kolkata
BACKUP_RUN_ON_STARTUP=false
```

The image is based on the chosen official PostgreSQL major. Database names that could be interpreted by libpq as connection strings/URIs are rejected in configuration, source sessions and archived restore descriptors. Source server, `psql`, `pg_dump`, `pg_dumpall`, `pg_restore` and isolated target tools must agree on the major. There is no automatic upgrade or server tuning. A native PostgreSQL 17 fixture demonstrates the algorithm on 17; it does not establish acceptance for an installed PostgreSQL 16 production fleet.

## Protected inventory v1

This shape is illustrative. Resolve every exact schema, inactive mapping, database, role and recovery input from the reviewed deployment catalogue and live registry before use. No tenant-specific defaults are built into the program.

```json
{
  "version": 1,
  "mode": "fleet",
  "systemIdentifier": "<reviewed-pg-control-system-identifier>",
  "postgresMajor": 16,
  "connection": {
    "host": "<reviewed-postgres-host>",
    "port": 5432,
    "user": "<existing-backup-role>",
    "passFile": "/backup/protected/postgres.pgpass",
    "sslMode": "verify-full",
    "sslRootCert": "/backup/protected/root.crt"
  },
  "databases": [
    {"name": "<metadata-db>", "kind": "metadata", "schemas": ["public", "kabipay_ops"]},
    {"name": "<company-db>", "kind": "company", "schemas": ["public", "<exact-company-schema>"], "tenantSchemas": ["<exact-company-schema>"]}
  ],
  "securityInputs": [
    {"id": "private-event-recovery-key", "path": "/backup/protected/recovery/private-event-key"},
    {"id": "reviewed-recovery-configuration", "path": "/backup/protected/recovery/configuration"}
  ],
  "files": {
    "mode": "snapshot",
    "root": "/backup/protected/file-snapshot",
    "approvalFile": "/backup/protected/file-snapshot-approval.json"
  },
  "remote": {
    "kind": "rclone",
    "configFile": "/backup/protected/rclone.conf",
    "root": "<configured-remote>:<bucket>/<application-prefix>/hrms-fleet-v1"
  },
  "workRoot": "/backup/work/fleet",
  "retentionDays": 30,
  "deadlineSeconds": 3600,
  "minimumFreeBytes": 1073741824,
  "allowedExtensions": ["plpgsql"],
  "verification": [
    {
      "database": "<company-db>",
      "role": "<existing-maintenance-role>",
      "positiveRead": ["<company-schema>", "<readable-table>"],
      "deniedRead": ["<company-schema>", "<existing-forbidden-table>"],
      "deniedWrite": ["<company-schema>", "<existing-forbidden-table>"],
      "notificationConflict": "<company-schema>"
    }
  ]
}
```

There must be exactly one metadata database and every company mapping, including inactive mappings, must be represented. All non-system schemas must be listed exactly. Company descriptors also require explicit `tenantSchemas`, a nonempty subset of `schemas` matching the tenant registry; shared public/control schemas are not tenant mappings. Canonical source-owned SQL reads `kabipay_ops.tenant_database` fields `tenant_id`, `db_type`, `db_host`, `db_name`, `schema_name`, `is_active`, `updated_at`; the inventory cannot supply arbitrary SQL or callbacks. The fingerprint includes the sorted mapping, database OIDs, global role-security state and protected configuration hash. It is a timestamped membership snapshot, not a monotonic registry version. The runner revalidates it after capture and again before publishing; admission, deactivation, remapping or database replacement produces incomplete state.

Backup credentials must already have full source read access and bypass RLS (or be superuser), permission for `pg_control_system()`, and the required role/dependency visibility. The tool never widens source privileges. `pg_dump` retains owners and ACLs; `--no-privileges` is not used. `pg_dumpall --roles-only --no-role-passwords` captures role definitions/memberships without password hashes. Required extension support is deliberately bounded to reviewed `plpgsql`, `pgcrypto`, `uuid-ossp`; unavailable dependencies fail rather than silently passing. Foreign servers/tables, subscriptions, event triggers and arbitrary tablespaces are unsupported and fail preflight. Do not remove real objects or grant broad access to make a capture pass; review a dependency-specific recovery extension instead.

## File and security coverage

Each company schema's `file_storage` references are read in the same exported snapshot as its dump. Missing tables, files, keys, permissions, size mismatches, unsupported source mappings, mutable file inputs and inconsistent snapshot evidence prevent `CAPTURE_COMPLETE`. `files.mode=none` is valid only when all captured company references are empty.

A `snapshot` input requires independently approved, immutable storage recovery inputs. The private approval is typed and binds the cluster, root and storage snapshot identity:

```json
{
  "kind": "hrms_file_snapshot_approval",
  "version": 1,
  "consistency": "APPROVED_MATCHING_STORAGE_SNAPSHOT",
  "sourceSystemIdentifier": "<same-reviewed-system-identifier>",
  "root": "/backup/protected/file-snapshot",
  "snapshotId": "<reviewed-storage-snapshot-or-fenced-export-identity>"
}
```

This is an operator attestation, not an automated storage snapshot or write fence. Obtain the separately approved snapshot/fence and prove matching database reference coverage before creating it. An arbitrary nonempty note is rejected. The tool hashes/copies every referenced object and verifies source content again after copying. A mutable local directory alone is insufficient. No source/backup file is deleted to manufacture success.

The default snapshot mapping accepts `LOCAL` with no bucket only. An approved object-store snapshot/export can use `files.sources` entries `{ "provider": "S3", "bucket": "<exact-bucket>", "root": "<immutable-export-root>" }` plus the matching approval root. Bucket/provider mismatches fail. The runner does not infer object versioning or claim a live object-store listing is a consistent file snapshot. Keep storage cleanup outside the capture fence. Required private-event keys, TLS recovery material, deployment image/configuration references and recovery credentials belong in explicitly inventoried `securityInputs`; an omitted dependency cannot be inferred from a database dump.

## Capture and completion

After capacity, schedule, inventory, storage and offsite permissions are reviewed:

```bash
cd /opt/apps/hrms
docker compose --env-file env/backup.env -f backup.compose.yaml --profile backup build backup-runner
docker compose --env-file env/backup.env -f backup.compose.yaml --profile backup run --rm backup-runner /usr/local/bin/backup-now.sh
```

A unique protected local run directory retains evidence. Each database uses a held repeatable-read exported snapshot for `pg_dump`, full schema fingerprint, deterministic streamed row hashes/counts, object/security inventory and file references. Sequence values are not MVCC: their proof comes from the archive's exact `setval` statements, with `databaseProofs[].sequenceStateOrigin=ARCHIVE_SETVAL`, and is compared to the restored sequence state. Subsequent live `nextval` calls do not change that archive proof. Captures are serial; sequential databases/files are explicitly `NOT_ATOMIC_ACROSS_DATABASES`. Final boundary checks reobserve each database's complete user-schema set and reject late schema admission/removal as inventory drift.

Artifacts are uploaded beneath `<application-prefix>/hrms-fleet-v1/runs/<runId>/` with bounded readback/hash verification. The immutable manifest is uploaded after required work; `CAPTURE_COMPLETE` containing its exact SHA-256 is published last. Failure leaves local `failure.json` with an explicit `INCOMPLETE_*` status and no remote complete marker. A failed publication also revokes any local completion marker and rewrites a staged local manifest to incomplete state. Treat unexpected process death, absent marker, overdue capture and missing current members as incomplete. Public command output contains status/run ID/manifest hash only; protected artifacts can contain private data and recovery keys.

Retention is scoped to this versioned application prefix. It never touches legacy `database/`, image archives or another application's prefix. Until a restore-verified set exists, deletion is held. The latest verified set is rehashed before retention and protected regardless of age; expired other complete runs are removed by exact manifest-owned paths. Errors stop completion. Failed evidence is retained and requires separately reviewed cleanup; no broad recursive local deletion is performed.

After separately approving activation, set the two schedule flags and start the independent runner with the same Compose/env arguments. Read Docker logs, whose retention is bounded in Compose. Source image archives are optional convenience; critical fleet capture does not wait for image archival. The fleet mode does not archive/delete image tars.

## Actual isolated restore verification

Run the verifier on a separate local recovery host as a non-root account with matching native PostgreSQL tools, adequate disk/RAM and an approved offline or egress-isolated environment. It does not need production database credentials or source connectivity: source connection fields are identity metadata, and source passfile/TLS files are not opened in restore mode. Provide only private offsite download credentials, the reviewed inventory/verification descriptors and a new destination under an owned parent.

```bash
python3 /path/to/backup-runner/fleet_backup.py restore \
  --inventory /protected/recovery-inventory.json \
  --run-id <exact-complete-run-id> \
  --destination /owned/rehearsals/<new-unique-directory>
```

Existing directories, shared/production destinations, a target with the source system identifier, corrupt/missing artifacts, source/tool major mismatch and unsupported locale providers fail closed. There is no host/DSN or arbitrary pre-existing PGDATA argument. The tool initializes a new SCRAM-protected cluster, binds loopback on a fresh port, disables preload/logical/background worker capacity, restores no subscriptions/tablespaces and never starts applications, SMTP, CDC or external callbacks. The isolated disposable verifier uses `initdb --no-sync`; no source durability setting is changed. OS/container egress isolation is an operator prerequisite, not something loopback listening proves.

Source roles are recreated without production passwords and explicitly mapped to `NOLOGIN`; a fresh random local superuser/passfile belongs only to the owned cluster. Database ownership/admission/settings and custom archive ACLs/default privileges are restored. Compare actual rows, sequence values, full schema definitions, functions/views/constraints/RLS and role/effective/default grants. Each reviewed verification descriptor performs a positive read, denied read, denied DELETE and the maintenance notification-shaped `INSERT ... ON CONFLICT ... DO NOTHING RETURNING id`, rolled back. The notification table needs an existing representative occurrence and the source-owned eight-column contract; absent representative data/permissions fail the receipt instead of inventing acceptance. Never add grants or insert real fixture rows into production for this rehearsal.

Every referenced file hash is checked. Only then is an immutable `hrms_restore_receipt` v1 with `RESTORE_VERIFIED`, exact manifest hash, database/security/file coverage and elapsed time written locally and uploaded beneath `receipts/`. The new cluster is stopped on success/failure; owned evidence remains. Failed restore has no verified receipt. If stop or receipt upload fails, report an operational error and retain evidence.

## Explicit legacy compatibility and rollback

`BACKUP_MODE=legacy-single` preserves the old `POSTGRES_*`/`BACKUP_*` one-database invocation. It is visibly `LEGACY_SINGLE_DATABASE_CAPTURE_ONLY`, cannot create a fleet manifest or restore proof, retains ACLs, and refuses legacy remote retention. Existing captures remain in their old prefix. Keep `BACKUP_REMOTE_RETENTION_ENABLED=false` for this compatibility mode. Review key/global-role/file gaps before relying on it. Do not call a single database dump fleet protection.

Rollback schedule activation by stopping only the independent backup service or disabling its schedule flag, after verifying another reviewed backup path is active. Preserve complete/verified sets, keys, source files and historical evidence. No database restore, application restart, slot/topic/offset deletion, source history cleanup or production data repair is part of this rollback.

The separate Kafka retained topics/offsets, ClickHouse history, exact deployed binaries/configurations and business recovery objectives remain explicit disaster-recovery dependencies. This rehearsal certifies only the stated PostgreSQL/file/security scope, never whole-platform DR or a common recovery point across databases.
