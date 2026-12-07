# WP-EVT-003 current-main DoD assessment — 2026-12-07

Accountable owner: Asrın Dündar

Assessment basis: existing framework implementation and Vision-consumer PR #252
(`99cfb267af66f765e1c0e182b4b7f5d65eb2ed38`); REAL post-merge acceptance at
`caf801f986e5e0a89198a2e37b03d57d228b2e12`; and successful exact-main `ci`,
`projectctl-full-regression` and `release` workflows. Historical VALIDATING
inventory is not a live lifecycle read; current Plane state is UNKNOWN.

| Criterion | Result | Evidence and disposition |
|---|---|---|
| DOD-WP-01 | PASS | The three declared WBS deliverables exist: processed-message ledger, consumer base library and duplicate/out-of-order suite against real JetStream. Current available Twin and Vision paths are assessed separately under DOD-WP-05. `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:packages/event-consumer/src/cap_event_consumer/ledger.py` `repo:packages/event-consumer/tests/test_jetstream.py` `repo:packages/event-consumer/tests/test_consumer.py` `repo:services/vision-service/tests/test_worker_idempotency.py` |
| DOD-WP-02 | PASS | `TEST-EVT-003-001/002` are registered in the test strategy and RTM §19.19. FR-EVT-005 records the post-merge run while keeping coverage and evidence `EVIDENCE_PENDING`; no full requirement acceptance is inferred. `repo:ci/test-strategy.json` `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:traceability/generated/evidence_coverage.csv` `run:RUN-EVT-003-POSTMERGE-20261207` |
| DOD-WP-03 | PASS | Exact merge main `caf801f986e5e0a89198a2e37b03d57d228b2e12`: `ci` 47752544656, `projectctl-full-regression` 47752544599 and `release` 47752544682 all succeeded. `run:47752544656` `run:47752544599` `run:47752544682` `repo:evidence/WP-EVT-003/POST-MERGE-2026-12-07.json` |
| DOD-WP-04 | PASS | The real common-framework suite covers duplicate/concurrent delivery, transaction failure, retry/NAK, process crash after commit before ACK, restart/redelivery and replay isolation; Vision consumer acceptance also passed. `repo:packages/event-consumer/tests/test_jetstream.py` `repo:packages/event-consumer/tests/test_consumer.py` `repo:services/vision-service/tests/test_worker_idempotency.py` `run:RUN-EVT-003-POSTMERGE-20261207` |
| DOD-WP-05 | PENDING | Common framework, Vision consumer and supporting Core outbox→JetStream→Twin path passed on disposable real infrastructure. AI, Scheduler and Automation application adoption, full AV-SCEN-05 composition, RES-DUP-001 protected-effect aggregation and DEP-023/024/025 integration readiness remain unverified. `repo:evidence/WP-EVT-003/FINAL-ACCEPTANCE.md` `repo:evidence/WP-EVT-003/RUN-EVT-003-POSTMERGE-20261207.json` |
| DOD-WP-06 | PASS | The framework emits scope/event/correlation/outcome/duration logs and exposes outcome counters through its health surface. `repo:packages/event-consumer/src/cap_event_consumer/consumer.py` `repo:packages/event-consumer/README.md` |
| DOD-WP-07 | PASS | The package README documents deployment, shutdown, rollback, poison-message handling and ledger preservation. `repo:packages/event-consumer/README.md` |
| DOD-WP-12 | PASS | Disposable PostgreSQL, JetStream and application-effect rows are engineering acceptance only; no factory observation, protected production execution or milestone evidence is claimed. `repo:evidence/WP-EVT-003/RUN-EVT-003-POSTMERGE-20261207.json` |

## Acceptance boundary

At the exact merge SHA, the framework suite passed six pure tests and 33 real
PostgreSQL/JetStream integration tests. The existing Vision consumer passed one
real-infrastructure test. The supporting Core outbox-to-Twin case passed one
real-infrastructure test. The three required current-main CI workflows also
passed on that exact SHA. `FR-EVT-005` remains `EVIDENCE_PENDING`: the current run does not
complete AV-SCEN-05, RES-DUP-001, or the three HARD integration dependencies.
No missing AI, Scheduler or Automation product was added under this WP.
