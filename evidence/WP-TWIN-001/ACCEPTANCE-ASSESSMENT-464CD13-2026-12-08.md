# WP-TWIN-001 post-merge technical DoD assessment — 2026-12-08

Accountable owner: Asrın Dündar. Technical closure is PR #333, merge SHA 6925609448e5e153d65115a1dd3d1eab448f6348. Exact current-main validation is bound to 464cd1310510166041610073fe321863b3a20e9d; PR #335 fixes the separate WP-TWIN-002 browser expectation discovered by the first post-merge CI run.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Deterministic projector, production/equipment/quality namespace handlers, EVT-002/EVT-003 consumer adapter, Twin persistence schema/read model and source-revision ledger are present. Hold observations do not set lifecycle. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/nats_consumer.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:services/operational-twin/migrations/0001_twin.sql` `pr:333` |
| DOD-WP-02 | PASS | Current trace registry validation has zero findings; FR-TWIN-001/002/009 bind to this run and EvidenceBundle. FR-TWIN-001 evidence remains pending for EV-L5. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-464CD13-20261208.json` |
| DOD-WP-03 | PASS | CI 47920016519, projectctl-full-regression 47920016460 and release 47920016461 succeeded on exact current main 464cd1310510166041610073fe321863b3a20e9d. `repo:evidence/WP-TWIN-001/CURRENT-MAIN-VALIDATION-464CD13-2026-12-08.md` |
| DOD-WP-05 | PASS | Six real PostgreSQL projection tests and one real Core outbox → JetStream → durable Twin projection integration test passed at current source. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-464CD13-20261208.json` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Projection health exposes freshness, world/branch scope, applied-event count, source revision and degraded reason; tests verify lag and recovery. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/tests/test_postgres_projection.py` |
| DOD-WP-12 | PASS | PostgreSQL rows and event payloads are disposable generated test inputs. No fixture data is presented as real manufacturing output or research evaluation. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-464CD13-20261208.json` |

## Remaining acceptance

This selected local DoD is supported by exact-main CI and a real disposable integration path. Formal AV-SCEN-01/E2E-01, FR-TWIN-001 EV-L5 evaluation, deployed service identity acceptance, and broader DN-EVT-SPINE and DN-RT-PG readiness remain open at their owning integrated acceptance gates. No live-factory claim is made.
