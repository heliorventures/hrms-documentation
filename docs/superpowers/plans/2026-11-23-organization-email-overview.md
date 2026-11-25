# Organization Pages and Tenant Email Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Deliver the approved Organization navigation and tenant-specific important email channel with consistent permissions and reusable runtime policies.

**Architecture:** Two linked plans keep the navigation change independently shippable. Email then adds its own schema/catalog/service policy, encrypted settings, authoritative event integrations and bounded worker behind disabled-by-default configuration.

**Tech Stack:** Existing React/TypeScript, Rust/Tokio/SeaORM, PostgreSQL/Liquibase and protected organization transport; lettre with rustls for the new SMTP adapter.

**Spec:** [Approved design](../specs/2026-11-23-organization-pages-tenant-email-design.md), approved for implementation planning on 2026-11-23.

## Global Constraints

- Planning only is currently authorized. Implementation, tests/builds, dependencies, staging/commits, real email and production operations have not run.
- No auto-commit; native executables only; no Dart/Flutter or `rtk`. Preserve unrelated dirty work and all current role assignments.
- Permission/scope determines feature access. Service SQL privileges are independent of custom end-user role names.
- Product behavior, security requirements, numeric limits and required verification are specified in the linked plans and approved design.

## Review Focus

1. Personal invitations and identity linking must remain reachable without membership: Organization Tasks 2–3.
2. Current company/employee scope, revoked access and custom-role equivalence must hold across UI/API/SQL: Organization Tasks 1–6; Email Tasks 1–3, 8–9.
3. Every approval/payslip/attendance writer must emit within its real transaction and only once: Email Tasks 4 and 6.
4. Credential isolation, private routing and DNS/TLS controls must survive forged inputs and outages: Email Tasks 2–3 and 5.
5. Process failure after SMTP submission must not cause automatic duplicate sends or business replays: Email Tasks 5 and 7.

## Execution Order

| Stage | Deliverable | Dependency and review gate |
| --- | --- | --- |
| 1 | [Organization Pages](2026-11-23-organization-pages.md), six tasks | Independent UI navigation improvement; no new business authority or email dependency |
| 2 | [Tenant Important Email](2026-11-23-tenant-important-email.md), Tasks 1–3 | Schema/catalog/service rights, encrypted settings and protected eligibility/recipient contracts; verify restricted roles before producer code |
| 3 | Email Tasks 4–6 | Integrate every actual domain transaction and validate the TLS SMTP adapter locally |
| 4 | Email Tasks 7–8 | Supervised worker and Email under existing Settings; delivery remains disabled |
| 5 | Email Task 9 | Rotation/rehearsal, complete coverage/security review and exact production proposal |

Tasks 4 and 5 of the email plan are independent once their prerequisites exist, but no parallel agents are assumed. Do not ship producer code before its schema and runtime privileges are verified. Organization's UI-only release may be proposed earlier without enabling the mail channel.

## Checkable Handoff

- [ ] User reviews the plans and selects native or subagent-driven execution, explicitly authorizing local implementation and the listed local tests/builds if desired.
- [ ] Executor reads applicable coding/lint guidance, confirms branches/index/dirty work and uses the worktree skill before product edits.
- [ ] Complete each plan's task gates, permissions matrix, restricted-role SQL tests and source-operation coverage; record what was actually run.
- [ ] Review all feature changes together and prepare exact production schema/grant/key/image actions. Ask for production approval only after those actions are concrete and reviewable.
- [ ] Leave all changes uncommitted and unstaged for the user's review unless separately instructed. If later asked to stage reusable work, honor the existing instruction to exclude all migration files.

## Self Review

The approved seven-part request maps to Organization Tasks 1–6 (page structure/purpose/Information/setup versus work) and Email Tasks 1–9 (important notifications, per-tenant encrypted SMTP settings, permissions and delivery). Current in-app notifications and the existing prejoining webhook remain unchanged. No feature is treated as delivered by a generic adapter or a mock-up alone.

Recommended execution: **Native**, with independent whole-feature security review before any rollout proposal. Most tasks share protocol/transaction/state-machine interfaces; a single implementer can keep those consistent at lower context cost. Subagent-driven execution remains available if the user prefers an independent implementation/review gate for each task. When model delegation is used, retain the user's dedicated GPT 6.1 sol summary before Astra and pass only scoped source/evidence.
