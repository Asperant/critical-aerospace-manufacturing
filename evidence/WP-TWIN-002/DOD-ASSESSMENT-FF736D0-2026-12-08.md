# WP-TWIN-002 current-main technical DoD assessment — 2026-12-08

Scope: selected WP-TWIN-002 DoD only. Technical closure remains PR #295 / `501b424605a37ddc20765484c54c9045e8a030b1`. Exact source main: `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`. This assessment does not claim broader AV scenarios, milestone readiness or final research acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic classification, revision/freshness metadata, gap detection and degraded-state behavior are present. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `pr:295` |
| DOD-WP-02 | PASS | Trace registry validation and strict drift pass after binding WP-owned records to exact source main; all four requirement evidence states remain pending where broader acceptance is open. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Current-main `ci` 48018765665, `projectctl-full-regression` 48018766125 and `release` 48018765792 succeeded at the exact revision. |
| DOD-WP-04 | PASS | Real PostgreSQL/NATS broker recovery passed in run 48018765665/job 147314374109; the exact-main smoke suite includes `test_twin_broker_recovery.py`. The same job passed two Core outbox-to-Twin tests and eight PostgreSQL Twin projection tests. `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Freshness and health reporting preserve degraded/stale state during incomplete recovery; current-main recovery integration passed. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator freshness/lag semantics are documented. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Verification used isolated infrastructure and generated payloads; no factory observation, production performance or aerospace certification is claimed. `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-FF736D0-20261208.json` |

## Acceptance boundary

AV-SCEN-07 five-minute outage / 15-minute drain targets, AV-SCEN-01/09, BENCH-PERF-CORE, broader EV-L4/final evaluation and DEP-035 remain open. These limits are not promoted by this selected-DoD assessment.
