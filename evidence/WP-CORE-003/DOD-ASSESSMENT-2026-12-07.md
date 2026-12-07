# WP-CORE-003 current-main technical DoD assessment

Scope: WP-CORE-003 selected DoD only. Product implementation is PR #128,
squash-merged at `6706249a885cdeea077279e30bd01ebbe04d4d8f`. This post-merge
refresh binds focused tests, trace and required CI to exact current main
`954ca161562776f6b7e73f423e97a7202c9bf053`.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Versioned typed hold/release/dispatch/maintenance-request contracts, idempotency ledger, revision/freshness checks, durable CommandOutcome and query surface exist. `repo:packages/contracts/registry/core.operational-command.v1.json` `repo:services/manufacturing-core/src/manufacturing_core/commands.py` `repo:services/manufacturing-core/src/manufacturing_core/command_persistence.py` `repo:services/manufacturing-core/src/manufacturing_core/query_v1.py` |
| DOD-WP-02 | PASS | Requirement trace implementation edges and generated views validate on exact current main. Broader FR-CORE-005 EV-L4 evaluation remains `EVIDENCE_PENDING`; this WP record does not promote it. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `repo:docs/03_Requirements_Traceability_Matrix.md` |
| DOD-WP-03 | PASS | `ci` 47729289810, `projectctl-full-regression` 47729289762 and `release` 47729289783 all succeeded on exact current main `954ca161562776f6b7e73f423e97a7202c9bf053`. |
| DOD-WP-04 | PASS | Current-main command tests cover stale/conflict/unresolved outcomes, malformed and unknown versions, context mismatch, duplicate/retry/restart, same-key/different-payload conflict and persistence failures. Real PostgreSQL command acceptance and durable outcome lookup/restart passed. `repo:services/manufacturing-core/tests/test_commands.py` `repo:services/manufacturing-core/tests/persistence/test_command_persistence.py` `repo:ci/tests/test_core_command_contract.py` |
| DOD-WP-06 | PASS | Structured command telemetry retains correlation/outcome/duration fields and Core health verifies runtime database access. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/health.py` |
| DOD-WP-07 | PASS | Core README documents command outcome, runtime role, verification and limits. `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | Validation used disposable PostgreSQL and development test inputs; no integrated manufacturing or final research result is claimed. `repo:evidence/WP-CORE-003/LOCAL-VERIFICATION.md` `repo:services/manufacturing-core/tests/persistence/test_command_persistence.py` |

## Acceptance still pending

DEP-027 / DEP-028 downstream command-consumer integration and the broader
FR-CORE-005 EV-L4 evaluation remain at their canonical later-stage gates. This
WP-scoped refresh makes no INTEGRATION_READY, capability or final research
claim. The current live Plane lifecycle state was not present in the authorized
queue read; no lifecycle transition is asserted by this record.
