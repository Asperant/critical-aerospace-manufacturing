# WP-HITL-005 local code verification

- Canonical WP: `WP-HITL-005`
- Branch: `wp/WP-HITL-005-approval-audit-record`
- Tested source commit: `5427d3f97719bed44af3f1da303f145b2dff62a4`
- Startability: `STARTABLE` at the tested canonical context.
- Disposable database: PostgreSQL 18 Alpine, database `cap_wp_hitl005`, container `cap-c02-wp-hitl005-pg-20261208`; stopped after the integration run.

## Results

- Approval audit record and store unit tests: 18 passed.
- PostgreSQL migration and store integration: 1 passed against the disposable PostgreSQL database.
- Test-strategy validation: PASS, 227 test files and 85 suites, no violations.
- Ruff: PASS.
- Pyright: PASS, 0 errors, 0 warnings, 0 informations.
- Trace validation: PASS, 306 requirements and 3,212 edges.
- `projectctl validate`: PASS. Existing `NEED_BY_AMBIGUOUS` and `REQUIREMENT_FIELDS_MISSING` diagnostics remain warnings.
- `projectctl startability WP-HITL-005`: `STARTABLE`.
- `git diff --check`: PASS.

An earlier preserved run under `LOCAL-RUN-WP-HITL-005-20261207T2132Z/` recorded the test-strategy registration gap before this change. The new registration now validates successfully; that prior result and its logs have not been altered.

## Scope and acceptance limits

This change registers and runs the immutable ApprovalRecord model, exact-binding snapshot and digest checks, append-only PostgreSQL adapter/migration, and component tests in the repository's unit and integration workflows. The append operation remains within the caller's transaction; protected effects must wait for commit.

This does not demonstrate integrated approval-service wiring or 100% formal protected-action coverage. Authentication, authorization/policy integration, migration registration, producer-to-command-to-effect wiring, the full `AV-SCEN-01` / `TEST-SEC-AUDIT` runtime checks, and downstream dependency acceptance remain outstanding. This evidence does not mark the WP DONE.

## CI note

Initial campaign PR checks exposed stale generated trace entries for the canonical requirement changes in ML-005, AI-004 and HITL-005. Each branch now contains an official trace-seed refresh; current-head CI remains to be confirmed.

## Trace registry follow-up

The official trace seed was regenerated from canonical `docs/03` §17 at source
revision `e03e6ee5bff02c70bb9cb7fc73ea38c0133fe259`, recording the implemented
ApprovalRecord storage references for FR-HITL-008 and NFR-SEC-010.

- `cap_trace drift --strict`: PASS, no drift.
- `cap_trace validate --base origin/main`: PASS, 306 requirements / 3,216 edges.
- Unit tests after the generated-only update: 18 passed.

The PostgreSQL integration result above used a disposable local database; the
trace seed update did not change package code or that test boundary. CI must
still pass on the current PR head.

## Current-main refresh

- Current main included: `e1f1d86e7d4641e091889d1fc09d4200bde2c1ec`.
- Current source revision: `ccc49212ed9ab7596e1b4c9b3a03863747fd9546`.
- Approval record and store unit tests: 18 passed.
- Test-strategy validation: PASS, 228 files / 86 suites.
- Ruff: PASS; Pyright: 0 errors, 0 warnings, 0 informations.
- Trace drift and validation: PASS, 306 requirements / 3,229 edges.
- `projectctl startability WP-HITL-005`: `STARTABLE`.
- `projectctl check-done WP-HITL-005`: `UNKNOWN` because the PR is not merged and post-merge evidence does not exist yet.

The disposable PostgreSQL migration/store integration above remains the recorded
real-infrastructure run. No product code in `packages/approval-audit/` changed
when current main was merged. This refresh did not rerun AV-SCEN-01, authenticated
approval-service wiring, formal protected-action coverage, or downstream
command/effect integration.
