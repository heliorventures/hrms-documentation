# Private PostgreSQL query-load evidence

`scripts/operations/postgres_query_profile.py` captures existing numeric statistics through the existing Docker Unix socket and PostgreSQL owner socket. Run locally on the authorized database host; this guide does not authorize deployment or production execution. It never installs extensions, resets statistics, changes server settings, exports query text, or reads application rows.

Create an owner-only directory (0700) and config (0600). Windows requires an owner-restricted ACL established by the operator; Python mode bits do not verify Windows ACLs. Protect all ancestor directories against untrusted replacement. Config has exactly these keys:

```json
{"postgresContainer":"hrms-postgres","systemId":"REPLACE_WITH_VERIFIED_NUMERIC_SYSTEM_IDENTIFIER","databases":["metadata","postgres"]}
```

Replace the identity and complete sorted inventory with independently verified values. Inventory includes every non-template database allowing connections, including `postgres`. It is not a tenant subset. Up to 16 database names are accepted; simple ASCII identifiers only. The example system identifier intentionally fails validation until replaced. No passwords, URLs, SQL, shell commands, connection flags or user-supplied filters are accepted.

Use a new destination filename each time; existing files are never overwritten:

```sh
python3 scripts/operations/postgres_query_profile.py snapshot --config /private/profile/config.json --output /private/profile/before.json
python3 scripts/operations/postgres_query_profile.py snapshot --config /private/profile/config.json --output /private/profile/after.json
python3 scripts/operations/postgres_query_profile.py compare --before /private/profile/before.json --after /private/profile/after.json --output /private/profile/delta.json
```

Take samples around a representative interval without resetting statistics. Inputs are bounded protected regular files; outputs are exclusive new private files, at most 256 KiB. Each fixed read-only transaction uses a 5 second statement timeout and 1 second lock timeout; the subprocess runner enforces 5 seconds per command, a shared 35 second collection deadline, bounded stdout and owned-process-tree cleanup. A failed or oversized collection produces no snapshot. CLI errors deliberately omit input, SQL, driver diagnostics and paths. Investigate failures privately; do not paste raw driver output into shared reports.

The first collection can introduce the profiler's own statement identities into existing statistics. Take one warm-up snapshot to a separate private file before the before/after pair. New application statements can still change the entry set during the interval; a failed continuity check is unverified evidence. Do not reset statistics or remove entries to make a comparison pass.

Supported collection is PostgreSQL 16 with extension 1.10 or PostgreSQL 17 with extension 1.11. Other versions fail closed. A missing extension is saved as `state: unverified`; never interpret this as no load, and do not install or reset anything to make the tool pass. Missing permissions, preload failures or incompatible extension schemas fail collection. Unsupported major/version and continuity states have explicit internal error codes; CLI exposes only a safe generic failure.

Comparisons require PostgreSQL 17 because its per-entry `stats_since` detects selective resets. PostgreSQL 16 snapshots remain useful as absolute metadata, but comparisons explicitly fail: PostgreSQL 16 cannot prove selective reset continuity from two endpoints. PostgreSQL 17 comparisons require matching system identifier, full database inventory, exact server version, postmaster start, global reset timestamp, deallocation count, per-entry statistics start and identical entry identities. Any counter decrease or entry appearing/disappearing fails the comparison. A busy server can legitimately fail these conservative gates; collect a new pair and record the limitation.

PostgreSQL documents the addition of `stats_since` to `pg_stat_statements` in the [PostgreSQL 17 release notes](https://www.postgresql.org/docs/17/release-17.html).

Each database is limited to 1,000 entries; SQL fetches 1,001 to detect overflow and fails rather than presenting truncated rankings. Snapshots contain numeric query/user/database IDs, top-level flag, reset timestamps and cumulative calls, execution/planning time, rows, shared/local/temp blocks and WAL counters. Planning time requires existing planning tracking to be meaningful; zero does not prove no planning cost. Rankings reference indices in the `queries` array and rank execution milliseconds, calls, shared block reads, temp block writes and WAL bytes separately. Block counters are not physical device I/O or elapsed wait time. No wait-event/table/index statistics are included.

These are deltas for the stable observed `pg_stat_statements` entries, not the whole workload. Existing tracking mode, utility/nested-statement coverage, disabled planning tracking, untracked statements, snapshot skew between databases and statistics update timing limit interpretation. Numeric query IDs do not reveal which business operation ran; retain the report privately and map IDs only through a separately authorized on-host investigation. Do not export SQL text, including normalized SQL that can still contain secrets.

Local verification (native commands, no production connection):

```powershell
py -3 scripts/tests/test_postgres_query_profile.py
py -3 scripts/tests/test_postgres_query_profile.py --run-native
```

The opt-in native test uses the existing disposable PostgreSQL 17 harness with synthetic numeric views. It verifies actual SQL parsing/results, identity inventory and missing-extension behavior. It does not install `pg_stat_statements`, exercise Docker/production owner permissions or prove workload reduction. Unit fixtures exercise resets, evictions, negative counters, inventory mismatches, unsupported majors, overflow, unexpected fields and read-only timeout wrapping.
