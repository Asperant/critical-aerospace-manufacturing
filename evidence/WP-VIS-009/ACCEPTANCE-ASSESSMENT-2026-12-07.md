# WP-VIS-009 post-merge technical DoD assessment

Accountable owner: Selman Özdemir. This assessment covers WP-VIS-009's selected DoD
(DOD-WP-01, 02, 03, 04, 06, 07, 12) on current main
`36d604281e060035756f0393f12b07dfdc0be804`. Product behavior was merged in PRs #293,
#298 and #306.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | Both 04 deliverables exist. Input allowlist enforcement is applied at request parse and on the store view before every byte read. Taint rejection tests are in place. FR-VIS-013 is implemented at the Vision input boundary. `repo:services/vision-service/src/vision_service/taint.py` `repo:services/vision-service/src/vision_service/request.py` `repo:services/vision-service/src/vision_service/pipeline.py` `repo:services/vision-service/tests/test_oracle_taint.py` `repo:services/vision-service/tests/test_oracle_taint_integration.py` `pr:293` `pr:298` |
| DOD-WP-02 | PASS | FR-VIS-013 REALIZED_BY points at the implementation. Coverage is IMPLEMENTED. Evidence is EVIDENCE_PENDING because EVALUATION is outstanding (not overstated). EXECUTED_AS/EVIDENCED_BY bind this run and bundle. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` `repo:evidence/WP-VIS-009/RUN-VIS-009-MAIN-20261207.json` |
| DOD-WP-03 | PASS | ci 47828054798, projectctl-full-regression 47828054692 and release 47828054716 succeeded on main 36d6042 at the first attempt. The REAL SeaweedFS step succeeded on main 9c8fe8d (ci 47825392813) at attempt 1. Attempt 2 was a re-run that also succeeded, used only to hold the live post-merge validation window, not a retry after failure. No quarantine applies (`ci/flaky_tests.yaml` has 0 entries). `repo:evidence/WP-VIS-009/RUN-VIS-009-MAIN-20261207.json` |
| DOD-WP-04 | PASS | Negative paths are covered: Oracle classification, a derived artifact, five evaluator or unknown lineage kinds, and a relabelled reference (rejected with zero reads). Embedded PNG/JPEG labels have no effect. No value is echoed. The worker NAKs and does not publish. A mutation check that disables the guard makes 12 tests fail. `repo:evidence/WP-VIS-009/README.md` |
| DOD-WP-06 | PASS | Each taint rejection is a structured WARNING with `rejection=ORACLE_TAINT`, `event_id`, `correlation_id` and a field-only reason. It is counted in `VisionWorker.metrics()["oracle_taint_rejected"]`. The existing vision-service health surface is unchanged. `repo:services/vision-service/src/vision_service/worker.py` `repo:services/vision-service/tests/test_worker.py` `pr:306` |
| DOD-WP-07 | PASS | No new operator action. Operators see rejections through the log and metric above. The one design decision, refusing derived artifacts with unverifiable lineage, is recorded with its rationale. It is a component-level choice inside FR-VIS-013, not an ADR trigger. `repo:evidence/WP-VIS-009/README.md` |
| DOD-WP-12 | PASS | All images are synthetic test images built in the tests. No fixture is presented as milestone or final evaluation evidence. `repo:evidence/WP-VIS-009/RUN-VIS-009-MAIN-20261207.json` |

## Remaining acceptance

These are not claimed and stay at their owning gates:
- FR-VIS-013 EV-L5 (EVALUATION, BENCH-VIS-001).
- AV-SCEN-11, Oracle-access negative scenario (Yavuz).
- Binding the production reader to the artifact registry (DEP-058 / DN-RT-OBJ, Yavuz).
