# ClickHouse lifecycle

The application renderer accepts `clickhouseMode: "enabled"` (default) or `"paused"`. Its canonical complete service inventory does not shrink. Paused mode excludes business/reporting/control history workers, archive, operator audit, private audit/delivery consumers and both private history readers. Workers already intentionally inactive retain `inactive-private-history`; other paused dependents use `paused-clickhouse`. Inbox, capture coordinator, PostgreSQL, Kafka, Connect, normal API/UI and source processes remain selected. Email remains independently false by default.

**Pausing private delivery also delays actual outgoing deliveries. History/reporting and archive-dependent operations are unavailable.** This is an explicit service outage for those features, not a claim of zero business impact. The lifecycle command does not add stale responses, query fallbacks or PostgreSQL scans. Existing API adapters keep their own unavailable/error contracts; uniform HTTP 503 behavior is not claimed. Do not treat a stopped/disabled reader as healthy.

## Owner contract

The permanent command is `hrms-clickhouse/scripts/lifecycle.py` (Python standard library), run on the existing Linux owner host with Docker Compose and Node available. Copy `config/lifecycle.example.json` to a protected owner file outside release artifacts and replace all placeholders. The deliberately invalid example project prevents accidental activation. The existing project, Compose file, env file and existing container must be specified: the command never guesses defaults. Files must be owned by the invoking owner, sensitive files mode 0600, parent paths owner/root controlled and not group/world writable; symlinks are refused. Preserve the existing deployment account. No permission weakening or credential copying is required by the command.

`partitions` is the explicit complete inventory of service/group/topic/partition/durable-sink identities. Inspect the current worker configuration and fresh broker metadata to populate it, including every partition of every subscribed business topic. Runtime group IDs and subscribed topics are checked against the existing containers and their binding files. Business group IDs include `.history.v2` or `.reporting.v2`; control uses `CONTROL_GROUP_ID`; private consumers use `PRIVATE_EVENT_GROUP_ID`. Private delivery consumes its source topic **and** `organization.delivery.history.<tenant>`, `work.<tenant>`, `retry.1.<tenant>`, `retry.2.<tenant>` and `retry.3.<tenant>`, all partition zero. Never omit those delivery topics. Private/control consumers require partition zero. Operator audit is also a consumer. Archive and private query servers are readers, without Kafka checkpoint rows.

The command accepts a restricted owner-produced JSON export. It does **not** implement or pretend to run a Kafka/ClickHouse live collector. Before production use, the owner must wire a reviewed read-only exporter which fetches the full broker partition list/retained ranges/commits and the actual durable sink acknowledgements. Merely knowing Kafka commits is insufficient. If any required checkpoint cannot be demonstrated, resume stays blocked. The export is trusted owner evidence, not cryptographically authenticated broker evidence; a hand-written success assertion cannot establish operational safety.

Exports have exactly these keys (replace sample identities and timestamp):

```json
{
  "version": 1,
  "checkedAt": 1796630400,
  "configSha256": "value printed by the dry run",
  "pauseId": "value printed after stopping workers",
  "activeServices": ["history-worker"],
  "partitions": [{
    "service": "history-worker", "group": "replace.history.v2",
    "topic": "replace.business.topic", "partition": 0,
    "sink": "organization.business_history",
    "brokerStart": "0", "committed": "0", "brokerEnd": "12",
    "sinkNext": "0", "state": "READY"
  }]
}
```

All offsets are decimal strings. `committed` is Kafka's next offset. `sinkNext` is a normalized durable acknowledgement frontier: all required sink work below it is safely acknowledged, not merely the largest observed event offset. Convert a last-processed durable checkpoint to a next offset only when its contiguous coverage and READY state are demonstrated. For business/reporting include durable ClickHouse writes plus metadata consumer acknowledgements; for control include the READY control checkpoint; for private history include the correct scope/generation checkpoint; for delivery work/retry/history include their durable source-side delivery/work/outcome state as applicable. Quarantine, partial frames, holds, missing checkpoints and unproven cross-topic coverage cannot be normalized to READY. An untouched empty stream may legitimately have committed/sinkNext zero only with positive evidence of the empty boundary. Do not invent an acknowledgement by adding one to a maximum row ID.

Checks require exact prior-active service and configured group/partition/sink coverage, no duplicate or extra rows, evidence collected after workers stop and no more than 120 seconds old, and `brokerStart <= committed <= sinkNext <= brokerEnd`. Resume also requires a new observation after verified server start, unchanged paused Kafka commits and durable sink frontiers which have not moved backwards. Missing commits, retention gaps, clock skew/future timestamps, stale/incomplete exports and altered identities block the command. Timestamps mean the time of actual read-only observations, never the time an old export was copied.

## Two-phase dry-run-first pause

Use the existing enabled application release initially. Each phase needs a fresh dry-run plan and the exact printed `planSha256`; any changed state, model, inventory or export invalidates it. Commands below are examples only; no production activation is performed by local tests.

```sh
python3 /opt/hrms-clickhouse/scripts/lifecycle.py pause --config /etc/hrms/clickhouse-lifecycle.json
python3 /opt/hrms-clickhouse/scripts/lifecycle.py pause --config /etc/hrms/clickhouse-lifecycle.json --execute --confirm <planSha256>
```

The first phase writes a durable pause fence, records **only actually running** selected dependents and their exact container IDs, gracefully stops them with a 90-second timeout, verifies none remain running/stopping, and returns `workers-stopped` plus `pauseId`. Previously inactive or manually stopped workers are not added to the resume set. It does not stop the server yet, because durable checkpoints must be read after consumers have stopped.

Collect the fresh protected export while ClickHouse remains available, then:

```sh
python3 /opt/hrms-clickhouse/scripts/lifecycle.py pause --config /etc/hrms/clickhouse-lifecycle.json --proof /etc/hrms/pause-proof.json
python3 /opt/hrms-clickhouse/scripts/lifecycle.py pause --config /etc/hrms/clickhouse-lifecycle.json --proof /etc/hrms/pause-proof.json --execute --confirm <newPlanSha256>
```

The second phase validates and persists exact checkpoints, rechecks dependent absence and export freshness, stops only the existing ClickHouse container and verifies it exited. Phase becomes `paused`. Render and review subsequent application releases with `clickhouseMode: "paused"`. `compose-active.json` keeps all independent processes selected. The normal release script refuses any running inactive dependent rather than silently leaving an omitted container alive. Enabled release startup is fenced by the protected `config/clickhouse-lifecycle-state.json` until owner resume completes. The state is deliberately outside generated artifacts and must be retained across releases. Never delete/edit it to bypass a blocked resume.

## Two-phase resume

Install a reviewed enabled application render without starting applications (the owner pause fence deliberately blocks enabled release startup). Keep exactly the same application definitions/images/activation and ClickHouse model/storage/container identities for this lifecycle transition. Changing images/configuration while paused requires a separately reviewed recovery/cutover; this command fails closed rather than recreating containers.

```sh
python3 /opt/hrms-clickhouse/scripts/lifecycle.py resume --config /etc/hrms/clickhouse-lifecycle.json
python3 /opt/hrms-clickhouse/scripts/lifecycle.py resume --config /etc/hrms/clickhouse-lifecycle.json --execute --confirm <planSha256>
```

The first phase starts the **existing** server, waits up to 120 seconds for its configured Docker healthcheck and leaves every dependent stopped. Phase becomes `server-ready`. Collect a new exact export from the broker and durable sinks; the pre-pause export cannot be reused. Then:

```sh
python3 /opt/hrms-clickhouse/scripts/lifecycle.py resume --config /etc/hrms/clickhouse-lifecycle.json --proof /etc/hrms/resume-proof.json
python3 /opt/hrms-clickhouse/scripts/lifecycle.py resume --config /etc/hrms/clickhouse-lifecycle.json --proof /etc/hrms/resume-proof.json --execute --confirm <newPlanSha256>
```

The second phase checks retained coverage and immutable identities, checks server health again and evidence freshness immediately before starting exactly the previously running containers. It verifies their running state, then removes the logical fence by persisting phase `enabled`. This verifies container liveness only: worker progress, external deliveries, history/reporting availability, backlog capacity and retained source coverage still need operational acceptance. A later normal release may activate independently selected groups through its ordinary reviewed policy.

## Failure and retention boundaries

No lifecycle operation uses `up`, `down`, image pulls, container recreation/removal, topic deletion, offset reset, replication-slot changes or volume deletion. The current contract supports the repository's explicit bind mounts; other storage layouts are refused until reviewed support exists. Existing server image ID, mounts/model, application model, consumer runtime group/topic binding and prior worker container IDs are receipt-bound. PostgreSQL, Kafka, Connect, independent monitoring/watchdog and ordinary application services are never lifecycle action targets.

A command failure retains the fence. Server health failure cannot start workers. A worker resume/readiness failure attempts to stop the same worker set and retains the fence; failed compensation remains `resuming` and requires explicit owner recovery. If the process dies during mutation, preserve state/lock/evidence and inspect actual containers before recovery. An interrupted server stop may require an owner-reviewed start of that same existing server, with dependents still fenced, to collect fresh proof and complete the phase. No reset/rebaseline or unconditional rollback is automated. A stale `.lock` must be investigated against its owner process before manual removal.

Kafka retention is finite: pause is not an indefinite preservation guarantee. Before pausing, budget broker disk growth/retention and the time to catch up. Independent monitoring must keep checking PostgreSQL/WAL, Kafka lag/retained ranges, disk and source health throughout. If retained data expires, this command blocks resume; source replay/recovery is a separate reviewed operation. There is no automatic stale-success fallback or claim that a retention gap can safely be skipped.

Local verification uses mocked Docker/phase orchestration and renderer tests only. No actual Linux owner permissions, production stop/start, live broker/sink export, restore, backlog load or external delivery has been demonstrated by those tests.
