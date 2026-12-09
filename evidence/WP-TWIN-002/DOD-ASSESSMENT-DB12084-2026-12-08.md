# WP-TWIN-002 current-main technical DoD assessment — 2026-12-08

Scope: WP-TWIN-002 selected DoD only. Implementation and recovery verification are recorded under PR #295 (technical closure `501b424605a37ddc20765484c54c9045e8a030b1`). Current main is `db12084c8ae15995b246ca09dc12c19aa6b7c3b8`. This assessment does not claim broader AV scenarios, milestone readiness or final research acceptance.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic classification, revision/freshness metadata, gap detection and degraded-state behavior are present. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `pr:295` |
| DOD-WP-02 | PASS | Trace registry validation and strict drift pass after binding these WP-owned records to the exact source-main revision; evidence states remain pending where broader acceptance is open. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Current-main `ci`, `projectctl-full-regression` and `release` runs 48012406131, 48012405885 and 48012405761 succeeded at `db12084c8ae15995b246ca09dc12c19aa6b7c3b8`. |
| DOD-WP-04 | PASS | Real PostgreSQL/NATS broker interruption/recovery test passed in run 48012406131/job 147293340352. Core outbox-to-Twin (2) and PostgreSQL Twin persistence (6) tests also passed at this SHA. `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Freshness and health reporting preserve degraded/stale state during incomplete recovery; current-main recovery integration passed. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator freshness/lag semantics are documented. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Verification used isolated infrastructure and generated payloads; no factory observation, production performance or aerospace certification is claimed. `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-DB12084-20261208.json` |

## Acceptance boundary

AV-SCEN-07's five-minute interruption and at-most-15-minute drain targets, AV-SCEN-01/09, BENCH-PERF-CORE and broader EV-L4/final evaluation remain open. `DEP-035` remains at its existing later-stage gate. These are not promoted by this selected-DoD assessment.
