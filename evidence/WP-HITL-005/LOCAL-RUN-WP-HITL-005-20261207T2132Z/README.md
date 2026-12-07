# WP-HITL-005 local verification

- Canonical WP: `WP-HITL-005`
- Branch: `wp/WP-HITL-005-approval-audit-record`
- Test base: `afaa08a85aa288a7a2f02e0fdcd66c553383ae52`
- Latest main base after evidence-only rebase: `9a4a2340ed0ca72db31176bdf6bb1b6394c08679`
- Final source commit: `93046973c6c8d8a7ec5656bc5e0d8d93709cd567`
- Final repository tree: `21431a9b169d0cc760449dc8a3b1b806570bd58d`
- Package subtree (same at test time and final commit): `86e494183c6be9af141ac1b27589a2abeaa949cb`
- Startability at the recorded base: `STARTABLE`
- Disposable database: PostgreSQL `18.6-alpine`, database `cap_wp_hitl005`; stopped and removed after the integration run.

## Results

- `uv sync --project ci --locked`: PASS.
- Package unit suite: `18 passed, 1 deselected`.
- PostgreSQL migration/store integration: `1 passed, 18 deselected`.
- Ruff check and format check: PASS.
- Pyright: `0 errors, 0 warnings, 0 informations`.
- `projectctl validate`: exit 0; existing canonical `NEED_BY_AMBIGUOUS` and `REQUIREMENT_FIELDS_MISSING` warnings remain.
- `projectctl startability WP-HITL-005`: STARTABLE.
- Test-strategy validation: FAIL, three package test files are not yet registered in `ci/test-strategy.json`. Open PR #332 (`WP-SEC-003`) also changes that shared registry; this branch leaves it untouched to avoid concurrent edits. The check must be rerun after that change can be integrated safely.

Raw command outputs are stored as adjacent `.log.gz` files and exit codes as `.exit` files. The logs are gzip-compressed without changing their contents. The integration test used only the named disposable database; no shared database was changed.

After the tests, main advanced by an evidence-only WP-CICD-002 commit. The source commit was rebased onto that main revision. The `packages/approval-audit` subtree hash stayed identical, so the recorded package test results apply to the final source commit. Startability was rechecked after the rebase.

## Scope and acceptance limits

This change supplies an immutable ApprovalRecord value model, exact-binding snapshot and digest checks, an append-only PostgreSQL adapter/migration, and component unit/integration tests. Append results remain inside the caller's transaction; protected effects must wait for commit.

This is not system-wide approval-service wiring or evidence of 100% formal protected-action coverage. Authentication, authorization/policy integration, migration registration, producer-to-command-to-effect wiring, the full `AV-SCEN-01` / `TEST-SEC-AUDIT` runtime checks, and downstream dependency acceptance remain outstanding. This evidence does not mark the WP DONE.
