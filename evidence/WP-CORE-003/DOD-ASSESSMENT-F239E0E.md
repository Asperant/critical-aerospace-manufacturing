# WP-CORE-003 current-main technical DoD assessment

Accountable owner: Asrın Dündar (canonical primary owner; technical evidence captured under the authorized campaign)

Scope: WP-CORE-003 selected DoD only. Product implementation is PR #128, squash-merged at `6706249a885cdeea077279e30bd01ebbe04d4d8f`. This refresh binds current-main checks and a real PostgreSQL command-persistence run to exact current main `f239e0ead269917c47325516b035eb5b2555bf6b`. Broader downstream acceptance remains at its canonical later-stage gate.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Versioned operational command contracts, idempotency ledger, revision/freshness checks, durable CommandOutcome and query surface exist. `repo:packages/contracts/registry/core.operational-command.v1.json` `repo:services/manufacturing-core/src/manufacturing_core/commands.py` `repo:services/manufacturing-core/src/manufacturing_core/command_persistence.py` `repo:services/manufacturing-core/src/manufacturing_core/query_v1.py` |
| DOD-WP-02 | PASS | Current-main trace validation and strict RTM drift check pass; requirement evidence remains at its honest current disposition, including pending broader FR-CORE-005 EV-L4 evaluation. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | `ci` 47784320357, `projectctl-full-regression` 47784320242 and `release` 47784320307 all succeeded on exact current main `f239e0ead269917c47325516b035eb5b2555bf6b`. |
| DOD-WP-04 | PASS | Two real PostgreSQL command-persistence tests passed on this current source: accepted command is durable/idempotent/queryable across a new ledger connection, and stale/unresolved outcomes persist. Current main unit tests also passed. `repo:services/manufacturing-core/tests/persistence/test_command_persistence.py` `repo:services/manufacturing-core/tests/test_commands.py` `repo:ci/tests/test_core_command_contract.py` |
| DOD-WP-06 | PASS | Structured command telemetry retains correlation/outcome/duration fields and Core health verifies runtime database access. `repo:services/manufacturing-core/src/manufacturing_core/observability.py` `repo:services/manufacturing-core/src/manufacturing_core/health.py` |
| DOD-WP-07 | PASS | Core README documents command outcomes, runtime role, verification and limits. `repo:services/manufacturing-core/README.md` |
| DOD-WP-12 | PASS | Validation used a disposable PostgreSQL 18 instance and development test inputs; no integrated manufacturing or final research result is claimed. `repo:evidence/WP-CORE-003/CURRENT-MAIN-VALIDATION-F239E0E.md` `repo:services/manufacturing-core/tests/persistence/test_command_persistence.py` |

## Acceptance still pending

DEP-027 / DEP-028 downstream command-consumer integration and the broader FR-CORE-005 EV-L4 evaluation remain at their canonical later-stage gates. This WP-scoped refresh makes no INTEGRATION_READY, capability or final research claim.
