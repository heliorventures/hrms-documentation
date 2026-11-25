# Important-email event coverage

This is the implementation ledger for the approved feature. It is not a production acceptance receipt. Email remains disabled until a separately reviewed installation, role assignment and tenant configuration.

## Transition ownership

| Event | Actual caller / owning writer | Intent behavior | Local evidence |
| --- | --- | --- | --- |
| Leave submission | Leave mutation → `submit_leave_request` | Only the active workflow step, category Leave | Actual restricted-login PostgreSQL writer rehearsal |
| Leave intermediate approval | Leave mutation → `approve_leave_request` | Newly active step; actor excluded | Actual writer rehearsal; failed intent rolls back workflow action/advance |
| Leave final approval/rejection | Leave mutation → `approve_leave_request` / `reject_leave_request` | Requester outcome bound to final action receipt | Actual writer, replay and rollback rehearsals; encrypted webhook remains in the same transaction |
| Organization leave decision | Signed source adapter → `decide_organization_leave` inside the transport-owned transaction | Same activation/outcome helpers, once | Joined owned rehearsal passed signed command/body checks, actual Leave decision rollback/commit/replay, both private mail-proof boundaries, current recipient SQL and fenced synthetic SMTP; external policy responder is an authenticated fixture |
| Leave withdrawal | Leave mutation → `cancel_leave_request` | Supersedes pending action; no email to its own actor | Actual writer and stale-eligibility rehearsal |
| Approved comp-off cancellation | Leave mutation → `cancel_approved_comp_off_leave` | Requester outcome, preserving ledger/audit transaction | Actual writer, fault rollback and existing in-app checks |
| Expense submission | Expense mutation → `submit_expense` | Current workflow reviewers only | Actual writer rehearsal |
| Expense intermediate/final approval | Expense mutation → `approve_expense` | Next active step / final requester outcome | Actual writer, duplicate replay and fault rollback; outcome survives an unrelated payment update |
| Expense rejection | Expense mutation → `reject_expense` | Final requester outcome | Actual writer and fault rollback |
| Travel submission/approval/rejection | Expense mutations → `submit_travel_request`, `approve_travel_request`, `reject_travel_request` | Same current-step/final-outcome contract | Actual writer, next-step and fault rollback |
| Tax proof submission/approval/rejection | Tax mutations -> `submit_tax_proof_line`, `approve_tax_proof_line`, `reject_tax_proof_line` | Scoped current reviewers, final requester outcome; identical pending retries preserve the original revision | Actual restricted-login commit/rollback/replay/supersession rehearsal passed |
| Profile submit/resolve/cancel | Employee mutations -> `submit_request`, `resolve_request`, `cancel_request` | Account-authorized ALL reviewers; private-value-free outcome; cancellation suppresses pending action | Actual linked and account-without-employment commit/rollback/replay/cancellation/privacy rehearsals passed |
| Timesheet weekly/batch/organization decisions | Attendance mutations and signed adapter -> `submit_timesheet_week`, `approve_timesheet_week_batch`, `reject_timesheet_week_batch`, `decide_organization_timesheet` | Active step / final action receipt; verified foreign actor aliases excluded | Actual owned writer commit/rollback/replay rehearsal passed; shared source transport has the joined Leave rehearsal; the deployed signed Timesheet journey remains release acceptance |
| Loan submitted/current/final request | `execute_with_funding_context` -> lifecycle/workflow; durable replay returns before emission | Submit/Decide/Withdraw only; no SaveRequest or posting events; full workflow definition rechecked | Actual Loan command commit/rollback/replay, financial-row preservation and full-workflow-definition rehearsal passed |
| Performance goals/appraisal/advancement | Goal/appraisal mutations, signed `ReviewSubmit`, common manual/deadline advance and scheduled population | Only actionable goal-set/manager review, goal approval or submitted manager-review outcome; no stage broadcast | Actual goals/appraisal/manual/deadline/reopen/scheduled writer, replay, scope revocation and rollback rehearsal passed; shared source transport has the joined Leave rehearsal; the deployed signed Performance journey remains release acceptance |
| Employee-visible payslip finalization | `finalize_in_transaction` after `PROCESSED` transition | Active linked employee users; none from draft/export/import | Actual calculation-draft silence, finalization rollback/commit and finalizer-self availability rehearsal passed |
| Missed punch-out | `attendance_day_runtime::expire_employee`, current-window and maintenance sweep | Only successfully persisted expiry, no fabricated checkout | Actual Attendance/maintenance expiry rollback, 23/25-hour DST, authoritative business-date and corrected-record suppression rehearsal passed |

## Authority and transaction rules

- Reviewers come from exact effective permission/scope pairs and current workflow rules. Role names, HR-wide broadcasts and the existence of an email address confer no authority.
- Local workflow selection uses one bounded SQL batch. Profile directory and Performance ALL management follow existing account authority even when an administrator has no employee record; all other employment-bound approvals retain their current employment/scope rules. Organization selection uses one installed-authority query and one explicit trusted metadata query, with current source employment/login verification. There are no per-candidate HTTP calls, mailbox reads or SMTP operations inside business transactions.
- Selection admits at most 1,000 candidates and a 512-link canonical reporting traversal. Overflow refuses the operation instead of silently omitting recipients.
- Dispatch rechecks eligibility, current source identity and destination configuration. A queued event is not an authorization proof and is not evidence of SMTP acceptance or inbox delivery.
- Existing in-app outcomes and private webhook/audit behavior are preserved. Owned writer fixtures supply their separate existing business prerequisites; those fixture privileges are not proposed new email grants. Additive email SQL is independently exercised under its exact restricted column profiles.

## Acceptance boundaries

Settings UI, guarded key rotation, native SMTP/store recovery and the fresh whole-feature source/security review have run locally. The joined Leave rehearsal uses an owned authenticated policy responder for the Organization service boundary; the real source transport constructs its sealed authorization. It then executes the real source transaction, signed eligibility/recipient proof checks, restricted recipient SQL, identity reservation and durable submission fence with synthetic SMTP phases. It proves rollback, replay and one send. It does not substitute for a deployed multi-service/provider acceptance.

Separate restricted-login native tests exercise current foreign membership, grant, employment, login and recipient metadata. Timesheet and Performance writers are independently rehearsed; their full deployed signed-command journeys remain acceptance checks for release. No external email, production installation or inbox-delivery proof is claimed. See the release review for the final regression receipts and remaining operational gates.

## Worker delivery evidence

Local owned PostgreSQL checks cover exact Notification mail/metadata privileges, two live leases across independent pools, immutable resolved identity, settings/cutoff fencing, safe retry bounds, 100-row terminal retention and terminal age protection. Authenticated private lookup removes at most 100 expired proof receipts for its company; unexpired replay protection remains enforced under the real Employee login. Synthetic SMTP phases and real test-process termination/database restart distinguish preparation retry from uncertain post-fence recovery. No external email was sent.

Native headless Chrome rendered the actual Email page at desktop/mobile sizes in light/dark themes, and all three Organization pages at desktop/light and mobile/dark sizes, using synthetic GraphQL fixtures with nonlocal page requests blocked. Viewport checks found no horizontal overflow after the selector-width correction; Email Information keyboard dismissal and the saved-account test action passed. This is browser-layout/interaction evidence, not live account or provider acceptance.
