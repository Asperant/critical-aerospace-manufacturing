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

Campaign PR checks observed on 2026-12-08 for #374 and #375 failed at `cap_trace drift --strict`: the trace registry differs from canonical requirements `FR-ML-004` and `FR-ML-005`. The new HITL-005 test-strategy and package checks pass locally; the shared ML trace drift needs correction on the WP-ML-005 branch and CI must be rerun against the resulting heads.
