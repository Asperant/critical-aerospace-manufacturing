# WP-TWIN-001 post-merge technical DoD assessment

Accountable owner: Asrın Dündar. This assessment covers WP-TWIN-001's selected local DoD. Current main is `fc09dda1b3c3ba319c035e72b863267e35301a9a`. Projection behavior has been present in merged PRs #254, #266 and #269; this evidence refresh does not add product code.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | The deterministic projector, production/equipment/quality namespace handlers, EVT-002/EVT-003 consumer adapter, Twin persistence schema/read model and source-revision ledger are present. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/nats_consumer.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:services/operational-twin/migrations/0001_twin.sql` `pr:254` `pr:266` `pr:269` |
| DOD-WP-02 | PASS | Existing requirement-specific test families and trace links remain intact. This refresh binds FR-TWIN-001/002/009 to the new exact-main run and EvidenceBundle, then regenerates the derived trace views. F0 FR-TWIN-001 remains EVIDENCE_PENDING for EV-L5; the two F1 EV-L2 requirements remain evidence-bound. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-FC09-20261207.json` |
| DOD-WP-03 | PASS | Required workflows succeeded at exact current main `fc09dda1b3c3ba319c035e72b863267e35301a9a`: CI 47801297297, projectctl-full-regression 47801297151 and release 47801297290. `repo:evidence/WP-TWIN-001/CURRENT-MAIN-VALIDATION-2026-12-07.md` |
| DOD-WP-05 | PASS | A real disposable PostgreSQL/NATS integration ran a Core hold command, relayed the accepted outbox event through JetStream and applied it through the Twin consumer into its durable projection. Original IDs/context and restricted runtime roles were verified. `repo:ci/integration/test_core_outbox_twin.py` `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-FC09-20261207.json` |
| DOD-WP-06 | PASS | Projection health exposes freshness, world/branch scope, applied-event count, source revision and degraded reason; integration tests verify lag status and recovery. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/tests/test_postgres_projection.py` |
| DOD-WP-12 | PASS | PostgreSQL rows and event payloads are disposable test inputs. No fixture data is represented as real manufacturing output or research evaluation. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-FC09-20261207.json` |

## Remaining acceptance

The tested consumer path satisfies this WP's current real-boundary integration slice. Formal AV-SCEN-01/E2E-01 and EV-L5 evaluation remain at their owning integrated acceptance gates; broader DN-EVT-SPINE and DN-RT-PG readiness is not certified here. No live factory data or deployed service identity acceptance is claimed.
