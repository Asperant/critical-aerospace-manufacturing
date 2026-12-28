# WP-CORE-004 selected DoD assessment — exact merge 4e484ad — 2026-12-19

## Binding

- WP: `WP-CORE-004`
- Protected command implementation: PR #445, merged as `4e484ad1bfd74eaeff947d536314b863f366dd9b`
- HITL trusted verifier contract: PR #377, merged before PR #445
- Exact merge SHA main CI: `ci` 50430172709, `projectctl-full-regression` 50430172725, `release` 50430172717 — all succeeded at the exact merge SHA.
- Real integration job: `ci` job 155601476754 passed, including Core initial migration and persistence against disposable PostgreSQL 18 and Core outbox → Twin durable projection integration.

## Selected DoD

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The WP deliverables are implemented: append-only route/rework visit history, split/merge lineage, and relational genealogy/exposure queries. PR #445 adds `ExecuteApprovedReworkDirective.v1`, schema, handler, verifier binding and migration `0011_approved_rework_command.py`. `repo:services/manufacturing-core/src/manufacturing_core/approved_rework.py` `repo:services/manufacturing-core/src/manufacturing_core/rework_repository.py` `repo:services/manufacturing-core/src/manufacturing_core/genealogy_queries.py` |
| DOD-WP-02 | PASS | Canonical FR-CORE-009/010/011/012 trace remains bound; no trace state was promoted by this assessment. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Required post-merge CI and current trace evidence are recorded at the exact command merge SHA. `repo:evidence/WP-CORE-004/POST-MERGE-2026-12-08.json` `run:50430172709` `run:50430172725` `run:50430172717` |
| DOD-WP-04 | PASS | Real PostgreSQL integration tests exercise idempotent append-only execution, wrong route/operation, verifier/receipt mismatch, missing exact permission, unauthenticated or mismatched actor, expiry, migration replay/checksum, and rollback. `repo:services/manufacturing-core/tests/persistence/test_rework_persistence.py` `run:50430172709` |
| DOD-WP-06 | PASS | No performance result is claimed; genealogy query scale benchmarks remain pending as separate WP verification work. `repo:evidence/WP-CORE-004/GENEALOGY-QUERIES.md` |
| DOD-WP-07 | PASS | This record is bound to actual merged source and successful exact-SHA CI; it makes no integrated scenario claim. `repo:evidence/WP-CORE-004/RUN-CORE-004-POST-REWORK-20261219.json` |
| DOD-WP-12 | PASS | Tests use synthetic engineering fixtures and disposable services; no factory performance or aerospace certification claim is made. `repo:evidence/WP-CORE-004/RUN-CORE-004-POST-REWORK-20261219.json` |

## Remaining acceptance boundary

This closes the implementation and negative-path criteria enabled by PR #445. It does not claim `AV-SCEN-01`, `BENCH-E2E-001`, `BENCH-RQ1-001`, or a performance-sanity result. DEP-029 remains a HARD `INTEGRATION@COMPONENT_READY` edge and is not represented as accepted by this evidence. The command's trusted verifier and consumption receipt are treated as approval verification/consumption only; the durable Core command outcome and append-only genealogy are the execution evidence. No cross-service atomicity is claimed.
