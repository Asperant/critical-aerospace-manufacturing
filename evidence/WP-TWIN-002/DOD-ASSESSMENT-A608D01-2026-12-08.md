# WP-TWIN-002 current-main technical DoD assessment — 2026-12-08

Scope: selected WP-TWIN-002 DoD only. Technical closure remains PR #295 / `501b424605a37ddc20765484c54c9045e8a030b1`. Exact current source main: `a608d01f07c6c9aeb1497192a68467afb1769a84`. This assessment does not claim broader AV scenarios, milestone readiness or final research acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic classification, revision/freshness metadata, gap detection and degraded-state behavior are present. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `pr:295` |
| DOD-WP-02 | PASS | Trace registry validation and strict drift pass after binding WP-owned records to current source main; requirement evidence states remain pending where broader acceptance is open. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Current-main ci `48027573813`, projectctl-full-regression `48027573430` and release `48027573974` succeeded at exact `a608d01f07c6c9aeb1497192a68467afb1769a84`. |
| DOD-WP-04 | PASS | Failure/recovery paths passed in the real broker recovery smoke test and Twin/PostgreSQL projection acceptance at `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a` (ci `48018765665`, job `147314374109`). Exact-main a608d01 unit checks passed, and scoped Twin source/test paths are byte-identical between those revisions; `t1-integration` was skipped at a608d01 by the changed-scope gate. `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Freshness and health reporting preserve degraded/stale state during incomplete recovery; current-main Twin unit tests passed. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator freshness/lag semantics are documented. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Verification used isolated infrastructure and generated payloads; no factory observation, production performance or aerospace certification is claimed. `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-A608D01-20261208.json` |

## Acceptance boundary

AV-SCEN-07 five-minute outage / 15-minute drain targets, AV-SCEN-01/09, BENCH-PERF-CORE, broader EV-L4/final evaluation and DEP-035 remain open. These limits are not promoted by this selected-DoD assessment. REAL integration evidence remains accurately attributed to `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`, not `a608d01f07c6c9aeb1497192a68467afb1769a84`.
