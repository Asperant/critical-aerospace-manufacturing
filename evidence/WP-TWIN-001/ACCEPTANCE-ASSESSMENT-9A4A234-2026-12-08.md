# WP-TWIN-001 post-merge technical DoD assessment — 2026-12-08

Accountable owner: Asrın Dündar. Technical closure is PR #333, merge SHA 6925609448e5e153d65115a1dd3d1eab448f6348. Exact current-main validation is bound to 9a4a2340ed0ca72db31176bdf6bb1b6394c08679; PR #335 fixes the separate WP-TWIN-002 browser expectation discovered by the first post-merge CI run.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Deterministic projector, production/equipment/quality namespace handlers, EVT-002/EVT-003 consumer adapter, Twin persistence schema/read model and source-revision ledger are present. Hold observations do not set lifecycle. `repo:services/operational-twin/src/operational_twin/projector.py` `repo:services/operational-twin/src/operational_twin/nats_consumer.py` `repo:services/operational-twin/src/operational_twin/postgres_projection.py` `repo:services/operational-twin/migrations/0001_twin.sql` `pr:333` |
| DOD-WP-02 | PASS | The PR evidence refresh binds FR-TWIN-001/002/009 to this run and EvidenceBundle; canonical §17, the seeded registry and generated views pass cap_trace validate and drift, repeated in PR CI. FR-TWIN-001 evidence remains pending for EV-L5. `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-9A4A234-20261208.json` |
| DOD-WP-03 | PASS | CI 47923151930, projectctl-full-regression 47923152206 and release 47923151932 succeeded on exact current main 9a4a2340ed0ca72db31176bdf6bb1b6394c08679; the t1-integration job was skipped for documentation/evidence-only changes. `repo:evidence/WP-TWIN-001/CURRENT-MAIN-VALIDATION-9A4A234-2026-12-08.md` |
| DOD-WP-05 | PASS | Six real PostgreSQL projection tests and one real Core outbox → JetStream → durable Twin projection integration test passed at exact main 464cd13; the selected source/test paths are unchanged at 9a4a234. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-9A4A234-20261208.json` `repo:ci/integration/test_core_outbox_twin.py` |
| DOD-WP-06 | PASS | Projection health exposes freshness, world/branch scope, applied-event count, source revision and degraded reason; tests verify lag and recovery. `repo:services/operational-twin/src/operational_twin/freshness.py` `repo:services/operational-twin/tests/test_postgres_projection.py` |
| DOD-WP-12 | PASS | PostgreSQL rows and event payloads are disposable generated test inputs. No fixture data is presented as real manufacturing output or research evaluation. `repo:evidence/WP-TWIN-001/RUN-TWIN-001-CURRENT-MAIN-9A4A234-20261208.json` |

## Remaining acceptance

This selected local DoD is supported by exact-main CI and a real disposable integration path. Formal AV-SCEN-01/E2E-01, FR-TWIN-001 EV-L5 evaluation, deployed service identity acceptance, and broader DN-EVT-SPINE and DN-RT-PG readiness remain open at their owning integrated acceptance gates. No live-factory claim is made.
