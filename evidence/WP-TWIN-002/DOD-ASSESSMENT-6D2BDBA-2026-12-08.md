# WP-TWIN-002 current-main technical DoD assessment — 2026-12-08

Scope: WP-TWIN-002 selected DoD only. The implementation and real broker-recovery verification are recorded under PR #295 (technical closure `501b424605a37ddc20765484c54c9045e8a030b1`). Current main is `6d2bdba81a383ad31eae38279942e3b568ee5701`. This is a technical evidence assessment, not a claim that broader AV scenarios, milestone readiness or final research acceptance passed.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Epistemic classification, revision/freshness metadata, gap detection and degraded-state behavior are present. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `pr:295` |
| DOD-WP-02 | PASS | Exact-main trace validation and strict drift both pass; requirement evidence states remain pending where broader acceptance is outstanding. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` |
| DOD-WP-03 | PASS | Current-main `ci`, `projectctl-full-regression` and `release` runs 47983311950, 47983311901 and 47983312038 succeeded at `6d2bdba81a383ad31eae38279942e3b568ee5701`. |
| DOD-WP-04 | PASS | Real PostgreSQL/NATS broker interruption, delayed ACK/redelivery, backlog drain and degraded-until-recovered semantics passed in run 47931178957/job 147019791420. Relevant implementation, test and browser paths are unchanged through `6d2bdba81a383ad31eae38279942e3b568ee5701`. `repo:ci/integration/test_twin_broker_recovery.py` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Freshness and health reporting preserve degraded/stale state during incomplete recovery. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/src/operational_twin/projector.py` |
| DOD-WP-07 | PASS | Operator freshness/lag semantics are documented. `repo:services/operational-twin/README.md` |
| DOD-WP-12 | PASS | Tests used isolated infrastructure and generated payloads; no factory observation, production performance, or aerospace certification is claimed. `repo:evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-4F56E32-20261208.json` |

## Acceptance boundary

AV-SCEN-07's five-minute interruption and at-most-15-minute drain targets, AV-SCEN-01/09, BENCH-PERF-CORE and broader EV-L4/final evaluation remain open. `DEP-035` remains at its existing later-stage gate. These are not promoted by this selected-DoD assessment.
