# Organization Pages Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Separate cross-company work from Organization setup without changing any business authority or losing existing operations.

**Architecture:** Share the current authenticated organization session, access refresh and command journal between two route shells. Use URL-backed sections and the current server-derived capability model. Reuse existing task components and move personal invitation/identity operations to a discoverable access page.

**Tech Stack:** Existing React 18, TypeScript, React Router, PageTabs/PageInformation, GraphQL generated clients and Vitest.

**Spec:** [Approved Organization Pages and Tenant Email Design](../specs/2026-11-23-organization-pages-tenant-email-design.md).

## Global Constraints

- This is a plan, not authorization to implement, run tests/builds, stage, commit or deploy.
- Native executables only; no `rtk`, Dart or Flutter commands. Use `npm.cmd` on Windows.
- Preserve current memberships, capabilities, role assignments, scopes, self-approval checks, source receipts and command reconciliation. Metadata administration never implies business access.
- No product code copied from the disposable preview; reuse the application's components, dark-mode and accessibility conventions.
- Keep Email inside existing Settings; its implementation is in the separate tenant-email plan.
- Before execution, use the worktree skill and confirm the actual branches/index/dirty files in every affected repository. Preserve `hrms-svc/scripts/rehearse-service-recovery.py` and unrelated work.
- No automatic staging or commits; the user's migration-excluding staging preference still applies to any later staging request.

## Review Focus

1. An invited user with no active organization must still be able to accept/link their identity: Task 3.
2. A saved URL may name a now-forbidden section or target: Tasks 1 and 4.
3. A late response after logout, principal or source-company change must not repopulate protected data: Tasks 2 and 6.
4. Navigation during an uncertain command must not resend it or lose its recovery receipt: Tasks 2 and 6.
5. A delegate-only or metadata-only administrator must get a useful landing page without business API requests: Tasks 1, 4 and 5.

## File Structure

Paths below are relative to `hrms-ui/` unless stated otherwise. New paths are decisions for the implementation, not existing files.

- `src/modules/organization-workspace/organizationPageModel.ts`: URL parsing, permitted sections and legacy administration mapping.
- `OrganizationSession.tsx`: shared source identity, organization selection, access refresh, command journal and scope construction extracted from the current page/shell.
- `OrganizationWorkspacePage.tsx`, `OrganizationWorkspaceShell.tsx`: business-only route and current task content.
- `OrganizationSettingsPage.tsx`, `OrganizationSettingsSections.tsx`: metadata settings route and section content.
- `OrganizationAccessPage.tsx`: current invitations/identity cards and no-membership landing flow.
- `OrganizationRolesAdmin.tsx`: role definitions/editor only; `OrganizationAssignmentsAdmin.tsx`: current binding operations, reusing `OrganizationBindings.tsx`.
- Existing `src/routes/organizationRouteConfig.tsx`, `src/navigation/navigationModel.ts`, `src/navigation/navigationWorkspaces.ts`, `src/auth/permissionService.ts`: register and discover the new routes without widening company permissions.

## Task 1: Define route state and capability filtering

**Files:** Create `organizationPageModel.ts`, `organizationPageModel.test.ts`; modify `organizationTasks.ts`, `organizationTasks.test.ts` under the module above.

**Interfaces:** Export `OrganizationPage = 'work' | 'settings' | 'access'`; `OrganizationSection` includes current business keys `inbox|team|progress|payroll|hr|history` and settings keys `companies|roles|assignments|relationships|directory|activity`. Export `resolveOrganizationLocation(search: string, access: OrganizationPageAccess): OrganizationLocation` and `organizationPageSections(page: OrganizationPage, access: OrganizationPageAccess): readonly SectionOption[]`. `OrganizationPageAccess` is `{ sourceReady: boolean; page: OrganizationPage; workspaces: readonly OrganizationWorkspace[]; companiesByOrganization: Readonly<Record<string, readonly OrganizationCompany[]>> }` using existing generated types and their current flags/capabilities. `OrganizationLocation` contains validated `organizationId: string | null`, `companyId: string | null`, `page: OrganizationPage`, `section: OrganizationSection | null` and `replaceSearch: string | null`. `SectionOption` is `{ value: OrganizationSection; label: string }`.

- [ ] Write `resolves_only_currently_permitted_sections`, `legacy_administration_maps_to_settings`, `revoked_company_is_removed`, `no_work_does_not_imply_no_settings` and `unknown_values_do_not_expand_access`. Include manager-only, manage-only, delegate-only and no-membership fixtures.
- [ ] After test authorization: run `npm.cmd test -- src/modules/organization-workspace/organizationPageModel.test.ts src/modules/organization-workspace/organizationTasks.test.ts` from `hrms-ui`; confirm the new tests fail for missing exports/old behavior.
- [ ] Implement pure parsing and canonicalization. Use query keys `organization`, `company`, `section`; accept old `tab`/`task` administration values only as explicit aliases. Malformed IDs are discarded before any API request. Do not add an unconditional organization-read permission.
- [ ] Rerun the focused command. Expected: all cases pass; no business section is returned merely because `canManage`/`canDelegate` is true. Hand the diff to review without staging/committing.

## Task 2: Extract a shared authenticated session and retain command recovery

**Files:** Create `OrganizationSession.tsx`, `OrganizationSession.test.tsx`; modify `OrganizationWorkspacePage.tsx`, `OrganizationWorkspaceShell.tsx`, `useOrganizationClient.ts` only if its existing owner key needs an input; retain existing query/command/revalidation helpers.

**Interfaces:** Export `OrganizationSession({page}: {page: OrganizationPage}): JSX.Element`. Extract `useOrganizationSession(): OrganizationSessionState` inside that file or a focused adjacent hook if necessary; state supplies the existing `OrganizationClientScope`, selected workspace, `OrganizationScope`, validated location and `OrganizationCommands`. Keep existing `ownerKey`, `organizationScopeKey`, command IDs and receipt serialization unchanged.

- [ ] Write `source_change_discards_late_workspaces`, `permission_refresh_reselects_section`, `uncertain_command_survives_page_navigation` and `navigation_does_not_execute_command`. Use deferred query promises and the existing command transport fixture.
- [ ] Run `npm.cmd test -- src/modules/organization-workspace/OrganizationSession.test.tsx src/modules/organization-workspace/useOrganizationCommands.test.tsx` after authorization; confirm new behavior initially fails.
- [ ] Extract the current page's workspace query, selected organization and journal. Derive selected IDs from Task 1. Key state by `ownerKey`, preserve the durable journal/reconciliation path, and ignore stale query completions. Keep scope/context providers around the current components rather than rebuilding their authorization.
- [ ] Rerun the focused tests and existing `OrganizationWorkspaceShell.test.tsx`. Expected: a source switch cannot display old records, and changing pages never issues a new business command. Review without commits.

## Task 3: Preserve personal organization access independently of administration

**Files:** Create `OrganizationAccessPage.tsx`, `OrganizationAccessPage.test.tsx`; reuse `OrganizationInvitationsCard.tsx`, `OrganizationIdentityCard.tsx`; modify the session header and `src/routes/organizationRouteConfig.tsx`.

**Interfaces:** Register `/organization-access`; render `OrganizationAccessPage` under source-ready authentication, not `organization:manage`. A **My organization access** header link appears on both Organization pages and the no-membership state. Card props and verified identity/invitation mutations remain unchanged.

- [ ] Write `invited_user_without_workspace_can_accept`, `identity_change_revalidates_session`, `signed_out_user_sees_source_signin`, `no_invitation_is_not_an_error` and `forged_invitation_still_uses_server_proof` using existing card mocks.
- [ ] Run `npm.cmd test -- src/modules/organization-workspace/OrganizationAccessPage.test.tsx src/routes/routeRegistry.test.ts`; expect the route/landing tests to fail before implementation.
- [ ] Move the cards from the always-visible main workspace into the access page. Preserve all confirmation/proof and refresh callbacks; no automatic acceptance. Keep a discoverable link in an empty workspace so users are not stranded.
- [ ] Rerun tests; verify accepting/linking is still a user action and does not depend on company business grants. Review without commits.

## Task 4: Split metadata settings, roles and assignments

**Files:** Create `OrganizationSettingsPage.tsx`, `OrganizationSettingsSections.tsx`, `OrganizationAssignmentsAdmin.tsx`, `OrganizationSettingsPage.test.tsx`; modify `OrganizationAdministration.tsx`, `OrganizationRolesAdmin.tsx`, `OrganizationWorkspaceShell.tsx` and route configuration.

**Interfaces:** `/organization-settings?organization=<id>&section=<key>` consumes Task 2's session. `OrganizationAssignmentsAdmin({scope}: {scope: OrganizationScope})` loads only role summaries needed by `OrganizationBindings`; Roles retains the existing capability catalog/editor and `canManage` controls. `OrganizationSettingsSections({scope, section})` reuses Companies, Directory, Relationships and Audit components without changing their commands.

- [ ] Write `manage_only_settings_has_no_business_fetch`, `delegate_can_assign_without_role_editor`, `roles_does_not_fetch_bindings`, `assignments_does_not_mount_role_editor`, `denied_section_does_not_fetch`, and `pending_install_is_not_shown_as_active`.
- [ ] Run `npm.cmd test -- src/modules/organization-workspace/OrganizationSettingsPage.test.tsx src/modules/organization-workspace/organizationCompanyLifecycle.test.ts`; expect missing route/section failures.
- [ ] Register the new route; remove Administration from business task content and map legacy administration links with replace navigation. Split Roles/Assignments while preserving server `organization:manage` versus `organization:delegate` decisions, current anti-self-grant/version protections and accepted-company activation states. Do not “fix” denied operations with extra business grants.
- [ ] Rerun tests and `src/modules/organization-workspace/organizationCommand.test.ts`. Expected: all existing setup actions retain their stable command/receipt contract; direct denied URLs mount no protected data component. Review without commits.

## Task 5: Match the existing navigation, Information and accessible page patterns

**Files:** Modify `src/navigation/navigationModel.ts`, `navigationWorkspaces.ts`, `navigationAuthorization.ts`, `src/auth/permissionService.ts`, `src/routes/organizationRouteConfig.tsx`, the two page shells and existing tour registration; add `OrganizationPageInformation.tsx` and `organizationNavigation.test.tsx`.

**Interfaces:** Keep `/organization-workspace`; add `/organization-settings` and personal `/organization-access`. Settings navigation visibility means at least one current metadata section is available; the direct route still revalidates server-derived organization access. Use existing `usePageTabs`/`PageTabs` and `PageInformation` instead of custom controls. Retain the source-company label and target-company selection where actionable.

- [ ] Write `search_finds_both_organization_pages`, `metadata_admin_has_settings_destination`, `business_user_has_no_settings_actions`, `back_and_refresh_restore_section`, `information_keeps_action_errors_visible`, and keyboard/focus assertions for the access link and tabs.
- [ ] Run `npm.cmd test -- src/modules/organization-workspace/organizationNavigation.test.tsx src/navigation/navigationWorkspaces.test.ts src/navigation/navigationSelectors.test.ts src/routes/RouteGuards.test.tsx` after authorization; confirm new destinations initially fail.
- [ ] Add the destinations to existing navigation/search grouping, retain old links, use focused forms and current feedback primitives, and move secondary instructions into Information. Preserve dark mode and narrow layouts. Do not create another Email/Company Settings sidebar entry.
- [ ] Rerun the focused command and review rendered desktop/mobile/dark-mode states locally. Browser evidence is separate from component-test evidence. Review without commits.

## Task 6: Whole-feature acceptance and release boundary

**Files:** Create `src/modules/organization-workspace/organizationPages.acceptance.test.tsx`; update `hrms-documentation/docs/runbooks/organization-workspace.md` and create a source-operation coverage table in that runbook.

**Interfaces:** The coverage table maps every current work/admin/invitation/identity/journal operation to its new URL, current server authority and test. This plan changes UI navigation only; any unexpected required backend contract change returns for review rather than silently widening access.

- [ ] Add an end-to-end component harness using real route/session logic with fixture transports. Exercise manager-only, metadata-only, delegate-only, source change during a request, permission revocation and uncertain command navigation. Assert no unauthorized requests and no duplicate command execution.
- [ ] After authorization, run the whole module: `npm.cmd test -- src/modules/organization-workspace src/navigation src/routes`; run `npm.cmd run graphql:check`, then `npm.cmd run build` and `npm.cmd run lint` only within the delegated check scope. Report baseline/unrelated failures separately.
- [ ] Reconcile the operation table against the pre-split components and the spec; inspect staged/index state without changing it. Document user acceptance steps without approving leave/payroll or altering memberships just for testing.
- [ ] Prepare the exact UI-only rollout/recovery review. Do not deploy, stage or commit. Technical checks, browser acceptance and production verification remain distinct.

## Self Review

Spec coverage: work/setup split (Tasks 1, 4, 5); personal access (3); stable commands/source invalidation (2, 6); every feature's current permissions (1, 4, 6); Information/accessibility (5); exact deployment boundary (6). Tenant email is deliberately delegated to the linked plan and is not required to ship this UI-only improvement.

All newly named interfaces are introduced before consumers. The five Review Focus cases are pinned to the tests named above. Tests/builds and implementation remain unrun pending authorization. No automatic commits are part of execution.
