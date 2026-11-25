# Organization pages and tenant important email — release review

Status: local implementation and scoped acceptance complete (2026-11-25). **Not a production approval or apply script.**

## Scope

Organization daily work, settings and access are separate permission-driven routes. Email remains within existing company Settings. Catalog actions are Read/Manage/Test with exact ALL scope and no automatic assignment. Existing in-app notifications are preserved. SMTP settings belong to the owning company; encrypted credentials/key files do not enter public artifacts.

## Installation order

1. Freeze reviewed source/artifact hashes and collect a fresh production inventory. Verify actual company UUID/database/schema/service-login mappings and existing audit prerequisites; do not infer them from role names or a test fixture.
2. Review and apply additive `0132_tenant_email` plus the exact runtime/metadata policy additions. Fresh and upgraded companies must both receive the three tables, guards, permission catalog and disabled singleton. There is no credential/data backfill. Installation failure stops before deploying writers that require these tables.
3. Build/pin the service and UI images from the reviewed source. Roll out the new code with `emailRuntimeEnabled=false` and disabled company settings. No old events are replayed by enabling the feature later.
4. Under a separate secret-publication review, install independent Notification-only company keys, the fixed public routing file, existing signed-service trust/company allowlists and CA. Validate private HTTPS routes and exact restricted-login SQL before enabling the worker switch. Preserve existing certificates and private material.
5. Explicitly assign company email permissions through Access. Organization roles and cross-company bindings remain separate; no HR/Admin defaults are changed.
6. Each company's administrator configures SMTP in the UI. A separately approved real saved-account test establishes provider acceptance. The administrator then explicitly enables categories; confirm fresh intended events and unchanged in-app behavior.

## Candidate container scope

The source changes affect only these application purposes. Final image digests, IDs and ordered replacement preconditions must be pinned from the fresh inventory before proposing the production command:

- Business producers/API: `shared-employee`, `shared-leave`, `shared-expense`, `shared-payroll`, `shared-tax`, `shared-attendance`, `shared-performance`.
- Scheduled producers/delivery: `shared-maintenance`, `shared-notification`.
- Organization private email authority: `organization`.
- Federated schema refresh: `shared-gateway` (the operator gateway does not gain company email fields).
- Shared UI artifact: `shared-ui`, `kabipay-ui`.
- Private route configuration: `shared-source`, `organization-internal` after the disabled-code phase.

These are candidate names derived from the renderer, not proof of the running fleet. PostgreSQL, Kafka, ClickHouse, CDC/history/archive and other business containers are outside this feature's replacement scope. Do not recreate an entire Compose project to deploy it. Serial replacement can briefly require request retries; no zero-interruption claim is made.

## Recovery

Disable delivery before changing a worker version. Preserve additive tables, immutable intents, audit data and all keys still required to decrypt existing ciphertext/recovery copies. Never clear uncertain submission state or replay deliveries as automatic recovery. A partial/uncertain SQL or Docker result stops for readback; no blind rerun. Restore a previous image/configuration only under reviewed state/compatibility preconditions. Existing business transactions are never reversed as an email rollback.

## Evidence gates

| Gate | Required proof |
| --- | --- |
| Database | Fresh/upgrade DDL, exact service-column grants, actual runtime login, row/JSON domain binding, real lock/RETURNING/claim paths, existing audit prerequisites |
| Producers | Each supported event's actual commit/rollback/replay and current reviewer/recipient checks; excluded event paths remain silent |
| Foreign authority | Signed foreign decision through the real source transport to transactional intent, current private recipient proof and fenced delivery |
| Credential lifecycle | Preserve/replace/clear, safe response, version conflict, both-key rotation preview/apply/resume and rollback on audit failure |
| SMTP/worker | TLS/STARTTLS/name/root/SSRF checks, bounded deadlines, definite versus uncertain response, lease/process crash, database restart, settings/authority race, fairness and retention |
| UI | Exact permission combinations, no unrelated directory read, role catalog scopes, conflict edit retention, keyboard/focus; desktop/mobile/dark browser review |
| Operations | Disabled-by-default render, key mounted only in Notification, fixed private routes, no secret-bearing public artifact, fresh whole-feature review |
| Production | Separate explicit approvals for schema/grants, keys/config, exact rollout, role assignments and real provider email |

## Current proof limits

The browser plugin cannot initialize on installed Node 22.18.0. Native headless Chrome/CDP supplied local browser evidence without a toolchain upgrade: four Email views and six Organization page views, synthetic data only, with exact viewport/overflow checks. This does not prove every populated section or live account flow.

The joined signed-command rehearsal passed with an owned authenticated Organization policy responder and synthetic SMTP phases. Actual source mutation/rollback/replay, private proofs, current recipient SQL and the submission fence ran together. Central policy/foreign employment SQL has separate native coverage. A deployed end-to-end Organization/identity/domain/Notification/provider journey remains a release acceptance gate.

Local Rust checks currently use installed Rust 1.98.1. The workspace's declared Rust 1.89 compiler has not been independently executed. External provider acceptance and production installation/deployment have not run. The final local aggregate and independent security findings are recorded below; refresh runtime/image evidence before requesting production approval.

## Final local evidence (2026-11-25)

- 21 owned-database acceptance suites passed with actual restricted service logins: schema/grant isolation, current local/foreign authority and recipients, settings, rotation, signed source-to-delivery integration, all producer families, lease/process/database recovery and restricted worker metadata.
- 58 Rust contract tests passed across Notification, Employee permission policy, Organization mail policy and private transport. The local runner's three admission tests passed.
- All 285 scoped UI tests passed in 54 files; type checking, the 1087-file GraphQL caller check and the production UI build passed. Changed implementation lint passed after fixing three formatting findings. Four legacy complexity findings and the existing codegen.ts project-inclusion error remain; HEAD/current complexity comparison confirms those four are unchanged. Whole-repository lint is not clean.
- All 19 renderer tests passed. Native Chrome/CDP checked four Email views plus six Organization page views with synthetic data, including mobile sizing and Email keyboard/test interaction.
- One fresh whole-feature security/spec review followed the required GPT 6.1 sol summary. No Critical defect was demonstrated. The joined acceptance gap was addressed by the owned signed-command rehearsal; receipt retention was re-graded Important and fixed with an observed native RED/GREEN and bounded expired-only cleanup.

The local evidence index is `.codex-tmp/organization-email-design-20261123/execution/final-acceptance.json` in the workspace. It hashes the separate regression reports. Source, tests and documentation remain on the existing branches, unstaged and uncommitted. Historical execution ledgers and original-worktree backups are retained because there is no committed history replacing them.

Still required before enabling production email: fresh runtime inventory and pinned images; exact schema/grant and key/configuration reviews; targeted rollout; deliberate role assignments; tenant SMTP configuration; approved saved-account provider test; deployed cross-company acceptance. Keep delivery disabled until those gates pass. No production action or real external email occurred in this local work.
