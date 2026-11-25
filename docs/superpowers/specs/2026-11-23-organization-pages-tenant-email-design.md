# Organization Pages and Tenant Email Design

Date: 2026-11-23 (Asia/Calcutta)
Status: Approved by the user on 2026-11-23 for detailed implementation planning. Product implementation, tests, external email sending and production rollout require subsequent authorization.

## Intent and decisions

Make Organization easier to navigate for people who perform cross-company work and people who configure it. Add a tenant-specific email channel for important business alerts, while preserving existing in-app notifications. Every feature remains permission driven.

The user selected separate Organization Workspace and Organization Settings pages (layout A), requested Email inside the existing Settings menu, and requires sender/account credentials to be configurable in the UI and stored encrypted in the database. Existing in-app notifications remain as they are; absent addresses, disabled email and delivery failures must not create an HR warning feed.

This is a coordinated UI, Rust service, database policy and deployment configuration project. React/TypeScript and the current Rust service architecture remain in use. No product code from the disposable HTML preview will be copied into the application.

## Approaches

| Choice | Tradeoff | Decision |
| --- | --- | --- |
| Separate Organization Workspace and Organization Settings | Clear distinction between daily work and setup; requires separate routes and legacy-link handling | User selected |
| One Organization page with grouped Workspace and Settings sections | Smaller navigation change, but retains another level of selection | Not selected |
| Tenant SMTP account configured in Settings | Fits user-managed Google sending accounts and the current requirement; encrypted credential and delivery operations are required | User selected credential-based configuration |
| Connect Google using OAuth | Avoids saved App Passwords but adds consent, token refresh and Google app setup | Outside the requested first release |

Do not send SMTP during a business transaction or use a general notification-row observer to guess important events. A durable tenant-local email intent written by the authoritative domain transaction is the proposed delivery architecture. It preserves committed business events across process failure without repeating the business action.

## Scope and boundaries

Included:

- Split current Organization work and administration, preserve current operations and permission semantics, and improve discoverability of invitations and identity/access state.
- URL-backed pages and sections with meaningful headings, permission-aware navigation, loading/error/empty states and contextual Information.
- Independent company email settings, safe secret replacement, a test-email action and four bounded important-alert categories.
- Durable, bounded delivery with retries, tenant isolation, operational diagnostics and no HR delivery-warning feed.
- Permission catalog, fresh-company provisioning, existing-company upgrade and runtime service SQL policies as one feature contract.

Excluded:

- Changes to company membership, current role assignments, leave approval rules, payroll calculations or other business policies.
- OAuth, inbound mail, campaigns, general announcements/celebrations by email, payslip attachments and arbitrary email composition.
- Cross-company administration of a company's SMTP configuration from Organization Workspace.
- A new shift-end reminder policy. Missed punch-out uses the existing authoritative attendance-day expiry.
- Replacing the existing global prejoining-email webhook in this release. That separately configured workflow remains unchanged and must not be silently redirected.

## Organization information architecture

### Organization Workspace

Keep the existing workspace entry and source-company login. Use URL section state for Approvals, My team, Company progress, Payroll, HR administration and History. Show only permitted sections and authorized target companies. Deep links identify the organization, section and selected company through validated route/query state; they never select a database or grant access.

A source-company switch, logout, principal change or permission refresh invalidates old page data, selected records, cached access decisions and pending request handlers. Abort or ignore stale responses. Preserve the existing durable command journal and reconciliation behavior; navigation must not resend commands. A pending command retains its command ID and expected version across reloads.

HR administration stays scoped to one selected company and keeps its existing employee, account/access, workflow, onboarding and separation operations. No new all-company write operation is introduced. History read and history export remain separate actions.

### Organization Settings

Add an Organization Settings entry separate from the workspace, visible when the current organization authorities permit at least one settings section. Proposed route: `/organization-settings` with URL-backed sections:

| Section | Purpose |
| --- | --- |
| Companies | Review membership/runtime state and use existing invitation and lifecycle actions |
| Roles | Create and review organization role definitions and capabilities |
| Access assignments | Bind people to roles and explicit company/employee scope; review activation/revocation state |
| Reporting relationships | Configure current cross-company management relationships and effective dates |
| Directory | Review the verified principal/employment directory |
| Activity | Review configuration activity separately from business history |

Split the current combined Roles and Grants screen into Roles and Access assignments. Reuse existing APIs and command flows. Display pending, installed, failed and revoked states faithfully; a local save acknowledgement must not be presented as an installed cross-company grant.

Retain company invitations and identity linking as personal organization-access operations. Move their current always-visible cards to a discoverable **My organization access** entry within the Organization header, available to an authenticated user without requiring organization administration or an existing organization membership. A user with an invitation but no workspace still gets the invitation/access landing state. Do not strand existing accept/link flows behind the new settings gate.

Preserve `/organization-workspace` and translate existing administration deep links to the corresponding settings section. Preserve valid organization/company selections. Unknown or forbidden sections resolve to the first permitted section; a user with none sees an access explanation, not another section's failed API calls.

### Interaction and content

Use existing PageHeader, PageTabs, PageTabPanel, PageInformation and feedback/form primitives. Provide concise headings, table actions and focused forms. Move reference material into Information; leave validation errors, scope, pending activation and consequences of an action visible next to that action. Retain dark mode, keyboard navigation, focus restoration, accessible labels and responsive tables/forms. Browser Back/Forward and refresh must preserve valid section selections.

## Permission contract

Role names are labels. Access is determined by the current effective permission/capability, scope and target-company authority. Membership or metadata administration alone never grants business access.

| Surface/action | Existing contract to retain |
| --- | --- |
| Approval inbox and decision | Corresponding `leave:approve`, `timesheet:approve` or `performance:evaluate`, current workflow assignment/eligibility, company/employee scope and self-approval safeguards |
| My team | Existing employee read, review and feedback capability for the particular fields/action; navigation visibility is not authorization |
| Company progress | `analytics:read` with current authorized company/employee scope |
| Payroll | Current scoped Payroll APIs; `payroll:manage` remains independent from HR and organization administration |
| Company HR administration | `employee:manage`, `role:manage`, `workflow:manage` or `onboarding:manage` for the actual operation |
| History | `history:read`; exports additionally require `history:export` |
| Organization configuration | Retain each current `organization:manage` / `organization:delegate` check; role definition editing and access assignment remain distinct authorities |
| Personal invitations/identity linking | Retain authenticated recipient proof and current acceptance/linking checks, independent of an administrator settings permission |

Do not add broad permissions merely to make the new pages load. Each route, section, query, field group and mutation must agree with the existing backend contract. Central-only administrators must be able to configure the organization without employee/payroll grants; business-only users must have a useful workspace without metadata administration.

### New email permissions

| Code | Allows | Conditions |
| --- | --- | --- |
| `email_settings:read` | View safe sender/transport fields, enabled event categories, version and credential-present indicator | Current company; ALL scope |
| `email_settings:manage` | Save sender configuration, replace/clear credentials explicitly, enable/disable email and change supported categories | Also `email_settings:read`; both at ALL scope; optimistic version check |
| `email_settings:test` | Send one rate-limited fixed test using saved configuration | Also `email_settings:read`; both at ALL scope; no settings mutation |

No permission permits reading saved credential plaintext or ciphertext through the API. `notification:manage`, `role:manage`, organization membership and `organization:manage` do not themselves confer these new email capabilities. Register the codes and descriptions in all typed/backend/database catalogs and make them assignable through existing Access management. Do not silently alter existing role assignments. Initial assignment of these new permissions is an exact rollout-review item.

The existing `/admin/settings` shell currently requires `role:manage` and loads an employee snapshot. Extend entry access to the union of its existing permitted sections and `email_settings:read`, while enforcing each section independently. An email-only administrator must neither require `role:manage` nor load the employee snapshot. Existing settings operations retain their current checks.

Service database privileges are fixed feature infrastructure, separate from end-user roles. New custom roles using supported application permissions must not require SQL GRANTs or a restart. New feature tables/queries ship with precise reusable service grants, including columns used by locks, conflict keys and RETURNING clauses. No broad table rights or bypass of row/tenant security for convenience.

## Settings Email

Email is a section inside the existing Settings structure, not a new sidebar menu. First-release configuration is local to the signed-in company. Organization-company selectors cannot change this context.

Show sender name, sender email, SMTP host/port, TLS mode, account email, whether a credential exists, enabled state and supported alert-category switches. Use a Gmail preset and an advanced public-SMTP option. Support implicit TLS on 465 or required STARTTLS on 587; no plaintext fallback or disabled certificate validation. Confirm sender/account requirements with a test, not by claiming a saved configuration is working.

The credential input is write-only. Blank means preserve; replace and clear are explicit operations. Validate all fields before saving atomically with a version check. Show safe status only, such as Not configured, Disabled, Configured or Test accepted. Do not display recipient-level failure feeds or warn HR about delivery problems.

The test action sends a fixed, non-sensitive template to the **saved SMTP account mailbox**, not an arbitrary typed recipient. SMTP account must therefore be an email address for this release. Rate-limit per actor and tenant, and audit the action without secrets. A read-only user sees safe configuration and no save/test controls; a manager without email permissions does not fetch email settings.

Google uses an App Password where account policy permits it; an ordinary Google password may not work. See [Google App Password guidance](https://support.google.com/mail/answer/185833?hl=en) and [Gmail SMTP protocol guidance](https://developers.google.com/workspace/gmail/imap/imap-smtp). No Google OAuth consent flow is included.

## Important events and recipients

Email adds a channel; it does not alter existing in-app settings, mutes, announcements, notifications or task records. Existing in-app preferences do not silently become email preferences. Tenant email configuration starts disabled, and there is no historical catch-up blast when it is enabled.

| Category | Authoritative trigger | Recipients |
| --- | --- | --- |
| Leave requests and decisions | Committed submission/current-step activation; committed decision or final outcome | Currently eligible current-step approvers for action alerts; requester for decisions/outcomes |
| Other approval requests and outcomes | Committed creation/activation or transition of an existing actionable approval workflow | Existing eligible reviewer set for the active stage; requester for meaningful outcomes |
| Payslip available | A payslip becomes employee-visible from a committed finalized/published payroll operation | The employee's active linked user account |
| Missed punch-out | The existing authoritative transition from OPEN to INCOMPLETE / MISSED_PUNCH_OUT at attendance-day expiry | The employee's active linked user account |

The proposed meaning of other approvals is the application's existing approval/review workflows, including expense/travel, tax, timesheet, employee profile-change, loan and assigned performance-review actions where those flows actually create an actionable review. It does not include general performance-cycle announcements or every status change. The implementation plan must enumerate each existing writer/decision path and its recipient contract before coding; a category is not complete if one path only has a generic event adapter without its transactional integration.

Determine recipients through each owning domain's existing workflow/scope rules, not through role names, a company-wide HR broadcast or the existence of an email address. Current-step activation matters: do not notify later approvers before their step is actionable. Multi-company approvers retain their verified principal/source employment reference; the recipient address comes from their verified linked source-company user, never an untrusted event address. The **request-owning company** selects the sender and link host. Use the existing protected organization identity/routing boundary for cross-company recipient resolution; the mail worker must not acquire arbitrary source-company database credentials.

Deduplicate leave events against the general approval category. One event/recipient/channel gets one intent even when the recipient has multiple roles or approval relationships. Avoid notifying an actor about their own action unless the existing domain explicitly requires it. Never synthesize an approval, punch-out or payslip merely to generate an alert.

Messages contain a fixed category template, company name and an authenticated tenant-specific link. Do not include leave reasons, medical information, salary/bank values, documents or attachment/download tokens. Approval links do not authorize decisions; the destination reauthenticates and checks current permissions. A cross-company recipient signs into their own employment company and navigates through the authorized organization target, rather than being forced to authenticate as a local user in the request-owning company.

## Persistence and delivery

### Company settings and encryption

Store one tenant-bound, versioned email settings record in its owning company database. Encrypt credentials with authenticated encryption and a random nonce, using a dedicated versioned email key and associated data binding tenant, setting ID and purpose. Do not reuse profile/private-event/signing keys. Keep the encryption key outside the database in protected runtime configuration; backups contain ciphertext, not the decryption key. Never serialize secrets into GraphQL responses, audit diffs, panic/debug output or transport errors.

Use key IDs for rotation. Keep the old key during a guarded re-encryption operation and verify every record before removing it. A missing/invalid key holds email delivery for the affected tenant with a fixed operational error category; it must not crash Auth/Payroll/Gateway or turn a business transaction into an SMTP failure.

### Durable intent

Use a small tenant-local email-intent table written within the same transaction as the authoritative business state change. A shared typed writer validates the event/category, owning tenant, resource/version, recipient reference and allowlisted action path. The domain supplies identifiers and templates, never arbitrary HTML, SMTP configuration or recipient addresses.

Record stable event ID, tenant ID, resource/type/version, recipient reference, template/version, authorization/routing reference, creation/expiry time, attempt/lease state and a unique `(tenant,event,recipient,channel)` key. Store only the minimum payload needed for the fixed message. Domain services receive INSERT on their required intent columns; they cannot read credentials or take over delivery state. A rollback leaves neither business change nor intent committed.

Emit intents for new committed transitions even when delivery is disabled, so the domain write does not read SMTP credentials or couple financial logic to mail availability. The worker marks disabled/unconfigured/category-disabled/missing-recipient events skipped; it does not retain them for later replay. Enabling or re-enabling records an activation cutoff and excludes older pending events. On configuration/account or category changes, do not replay skipped events. This also prevents an outage backlog from becoming an activation-time blast.

An intent-insertion failure is a database transaction failure and rolls back that business operation; SMTP failure never does. Additive schema and runtime grants must be installed and verified before enabling producer code. A missing optional email key must never prevent intent insertion.

### Worker and eligibility

Reuse the Notification service's tenant-bound connection/cache and trusted active-tenant routing through a supervised background worker. It uses the existing restricted Notification runtime identity with new precise mail-table and recipient-resolution privileges, not an end-user's role and not a shared superuser. Keep concurrency/batches bounded and fair across tenants, with shutdown cancellation and backoff. A failing tenant cannot hold every tenant's batch or API readiness.

Claim work with a short database transaction, lease and fencing token; commit the claim before network I/O. Recheck current tenant status, enabled configuration/category, activation cutoff, expiry, active linked recipient and address before sending. For **action-request** alerts, also recheck current workflow/stage eligibility and suppress resolved, cancelled or superseded actions. For **decision/outcome** alerts, completion is the trigger rather than a suppression reason: deliver the committed outcome to its requester while the recipient/link remains authorized, unless that outcome itself has been superseded by a correction/reversal. Suppress corrected missed-punch action items. A domain adapter must use the existing authoritative eligibility rules with a reviewed narrow SQL/API contract. Do not grant Notification broad financial or profile reads to perform this check. For cross-company recipients, use the protected source-company identity/routing contract, with no address copied into untrusted event payloads.

Resolve the current address at dispatch. Inactive/deleted/no-address users and disabled/unconfigured senders are skipped without HR warnings. No fallback to another tenant's sender. Keep tenant setting-version/config validation adjacent to the dispatch attempt; a change fences unstarted attempts. An already in-flight SMTP submission cannot be recalled, and the settings UI must not promise immediate recall.

Require timeouts, authenticated TLS, validated SMTP responses and sanitized error classes. Prevent SMTP configuration from becoming an internal-network probe: restrict ports, reject URL syntax and control/header characters, reject loopback/private/link-local/metadata destinations and mixed DNS answers, and enforce the same destination policy at connection time against DNS rebinding. Preserve hostname certificate verification. Operational egress policy provides an additional boundary.

Delivery states distinguish queued/leased, accepted by SMTP, retryable failure, permanent failure, skipped, expired and uncertain submission. SMTP acceptance does not prove inbox delivery. Use stable Message-ID and event ID, but do not promise exactly-once email. Retry failures known to occur before acceptance with bounded exponential backoff. A lost acknowledgement after DATA can be uncertain: record it for restricted operator readback, do not automatically resubmit it and risk duplicate mail. Expired leases after a process crash require the same before-send versus in-flight distinction; uncertain attempts cannot be silently reclaimed as unsent.

Proposed limits: two concurrent SMTP attempts per tenant, 20 intents per claim batch, 30-second network attempt deadline, five known-safe retries within 24 hours, approval-action expiry at 24 hours, and seven-day expiry for payslip/outcome/missed-punch alerts. Domain adapters suppress no-longer-actionable requests even before expiry. These are engineering defaults for design approval, not existing user business policy.

### Operational visibility and retention

Audit configuration changes, secret replacement/clear, enable/disable and tests with actor, tenant, version, timestamp and changed safe field names. Record delivery counters and fixed error categories for restricted operators; no raw SMTP transcript, credentials, message body or recipient address in normal logs. Do not create HR notifications for skipped, retrying, failed or uncertain deliveries.

Proposed retention: discard any transient rendered content immediately after the attempt, retain minimal terminal delivery metadata for 30 days, then purge it in bounded tenant maintenance. Preserve longer-lived source business/audit records under existing policy. Monitor queue age, failures and uncertainty without exposing per-user details in HR screens.

## APIs and repository responsibilities

- UI: separate Organization route shells, permitted URL-backed sections, split Roles/Assignments, personal access entry, Settings Email forms and typed permission checks.
- Organization service: preserve current capability/command APIs and authorization; change only contracts necessary for route data independence and trusted cross-company mail recipient routing. Do not weaken local company checks.
- Notification service: safe settings query, versioned save mutation, bounded saved-account test action, encrypted credential handling and supervised delivery worker.
- Owning domain services: typed transactional intent writers for every in-scope authoritative transition; narrow eligibility adapters and deduplication/supersession semantics.
- Database: additive settings/intent schema, canonical permission catalog, precise domain/Notification service grants, isolation constraints and consistent fresh/upgrade provisioning.
- Documentation/deployment: dedicated encryption-key configuration, egress/TLS/provider guidance, disabled-by-default enablement, secret rotation, diagnostics/retention and staged rollout/recovery runbook.

Use the existing React, GraphQL, async Rust, cryptography and service-lifecycle patterns. The builder may choose cohesive module boundaries and a maintained SMTP library after checking its official API and dependency compatibility. Avoid adding synchronous service-to-service calls to ordinary page loads or extending the Organization service with arbitrary tenant credentials.

## Verification and acceptance

No tests or database operations are authorized by design approval alone. The implementation plan must list focused commands for separate authorization.

Required coverage:

1. Every current Organization operation remains reachable; permitted deep links, browser navigation, refresh, activation/revocation, source-company switching, personal invitations and pending-command reconciliation work.
2. Business-only, metadata-only, delegate-only and email-only users get valid independent landing pages; hidden sections make no protected requests.
3. Permission tests exercise each action with allowed/absent/wrong-scope/revoked credentials, forged target company and direct API/URL access. Custom roles behave identically for the same permissions/scopes. Isolated fixtures remove any need for real users' passwords.
4. Real restricted service database roles execute every new projection/insert/upsert/claim/RETURNING/lock path; fresh and upgraded company policies match. Schema/permission changes must not be tested only as the database owner.
5. Secret lifecycle covers preserve/replace/clear, nonce/tenant/purpose binding, concurrency, missing key, rotation, safe responses/logs and cross-tenant denials.
6. Local SMTP simulation covers TLS/STARTTLS, certificate errors, credentials, DNS/SSRF denial, timeouts, safe retry, accepted/uncertain outcomes, crash/lease recovery, deduplication, fair batching and shutdown.
7. Each alert trigger covers commit/rollback, repeated command/event, active-step recipient scope, cross-company routing, finalization versus draft, existing attendance-day/DST rules, inactive/missing-address recipients, disabled categories, supersession and no historical replay.
8. Existing in-app notifications/preferences remain unchanged; no general announcements/celebrations are emailed and no HR delivery warnings appear.
9. Before production: review exact schema/grants, key publication and image/container scope; keep the application online using additive installation and serial replacement. Email remains disabled until the company's administrator explicitly configures, tests and enables it. Real external test-email sending requires explicit approval.

Technical verification and real account/browser/provider acceptance are separate evidence. No claim of production readiness follows from the preview or this design.

## Deployment and recovery constraints

Use additive schema/catalog/grant installation first, then producer/Notification/UI code with delivery disabled, then approved key/configuration publication, and finally explicit tenant enablement. Preserve existing in-app behavior throughout. Schema installation failure stops before dependent code is deployed. A partial rollout stops for readback; do not blindly rerun uncertain steps.

Disabling email stops new delivery attempts and suppresses older unsent work; it does not reverse an approval, payroll or attendance transaction. Rollback keeps durable intents/schema and keys needed to read existing ciphertext, and disables delivery before changing worker versions. Do not delete secrets, intents, grants or audit records as automatic recovery. Any production DDL, grants, role assignment, secret publication, container replacement or real email test needs a concrete reviewed action and the user's explicit authorization.

## Source anchors

- `hrms-ui/src/modules/organization-workspace/OrganizationWorkspacePage.tsx`, `OrganizationWorkspaceShell.tsx`, `OrganizationAdministration.tsx`, `OrganizationRolesAdmin.tsx`, `organizationTasks.ts`
- `hrms-ui/src/hooks/usePageTabs.ts`, `src/components/common/PageInformation.tsx`, `src/auth/permissionService.ts`, `src/auth/permissions.ts`, `src/modules/admin/AdminSettingsPage.tsx`
- `hrms-svc/crates/kabipay-organization/src/policy.rs`, `workspace.rs`, `roles.rs`, `directory.rs`, `relationships.rs`, `audit_history.rs`
- `hrms-svc/crates/kabipay-notification/src/main.rs`, `services/notification_service.rs`, `services/notification_preference.rs`
- `hrms-svc/crates/kabipay-leave/src/services/leave_service.rs`, `kabipay-payroll/src/services/payroll_finalize.rs`
- `hrms-svc/crates/kabipay-attendance/src/services/attendance_day_runtime.rs`, `kabipay-tenant-maintenance/src/main.rs`
- Disposable source review and selected preview: `.codex-tmp/organization-email-design-20261123/REVIEW-NOTES.md` and `organization-settings-permissions-v4.html` (not product implementation)
