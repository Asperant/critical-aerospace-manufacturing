# WP-TWIN-001 current-main technical DoD assessment — 2026-12-08

Scope: selected WP-TWIN-001 DoD only. Technical closure remains PR #333 / `6925609448e5e153d65115a1dd3d1eab448f6348`. Exact current source main: `f50d8516bc97567ca8828addce11543f73b3a4f4`. This assessment does not claim broader AV scenarios, milestone readiness or final research acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Twin projector, source revision tracking and consumer integration are present. `repo:services/operational-twin/src/operational_twin/` `pr:333` |
| DOD-WP-02 | PASS | Trace validation and strict drift pass after binding the WP-owned run/evidence; coverage and evidence states remain at their recorded levels. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Current-main ci `48024181677`, projectctl-full-regression `48024181834` and release `48024181790` succeeded at exact `f50d8516bc97567ca8828addce11543f73b3a4f4`. |
| DOD-WP-05 | PASS | Real PostgreSQL/NATS integration at `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a` passed the 5-test smoke suite (including broker recovery), 2 Core outbox-to-Twin tests and 8 PostgreSQL projection tests. Twin implementation/integration test paths are byte-identical through `f50d8516bc97567ca8828addce11543f73b3a4f4`; current-main integration was skipped by the scope gate. `repo:ci/integration/test_core_outbox_twin.py` `repo:ci/integration/test_twin_broker_recovery.py` |
| DOD-WP-06 | PASS | Correlation/context and health semantics are present on the projection path; current-main unit/typing checks passed. `repo:services/operational-twin/src/operational_twin/` |
| DOD-WP-12 | PASS | Acceptance used isolated integration services and generated test payloads; no factory observation, production performance or aerospace certification is claimed. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-F50D851-20261208.json` |

## Acceptance boundary

EV-L5, formal AV-SCEN-01/E2E-01, deployed identity acceptance and broader integration readiness remain open. These limits are not promoted by this selected-DoD assessment. REAL integration evidence is attributed to `ff736d0cb0a8b6ab32f78aaad3169d24c4954f4a`, not `f50d8516bc97567ca8828addce11543f73b3a4f4`.
