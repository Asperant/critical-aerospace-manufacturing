# WP-VIS-005 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
Provenance binding, the package lock, the calibration record, tooling and evidence
were merged in PR #485 (main `29dc1d2`).

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist.<br>(1) Provenance fields: `pipeline_identity` is built only from committed, locked packages (`vision_service.provenance`). A test binds the runtime identity to them.<br>(2) Confidence fields and a calibration artifact: `vision-sv-detector-platt@1.0.0`, fitted on CALIBRATION.<br>(3) Provenance tests: TEST-VIS-005-001.<br>Tasks done: ModelVersion/PreprocessingVersion binding; calibration procedure and artifact (`training/calibrate.py`); immutability of referenced packages via `LOCK.json`. `repo:services/vision-service/src/vision_service/provenance.py` `repo:evidence/WP-VIS-005/README.md` `pr:485` |
| DOD-WP-02 | PASS | FR-VIS-007 and FR-VIS-008 REALIZED_BY point at the modules and records. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for INSP-VIS-DATASET and BENCH-VIS-001. The notes state that calibration is synthetic only. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #485 merged with all required PR checks green. On main `29dc1d2`, ci 50294674343 and release 50294674215 succeeded. The ci run executes the new lock and calibration checks. projectctl-full-regression 50294674310 fails only `test_dependency_baseline_and_findings`. That test has failed on main since `430acca` (#470, DEP-048 precision count). This change does not touch it, and the owner has been notified on #470. No quarantine applies. `pr:485` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | Negative paths are tested.<br>- Lock: modified, removed and unlocked packages; a malformed lock.<br>- Provenance: an unknown model, an inexpressible task, a preprocessing mismatch.<br>- Calibration record: 11 broken bindings, including a FINAL_TEST fit, changed parameters, a non-monotone map and a tampered report hash.<br>- Calibration runtime: an out-of-range confidence; a degenerate fit. `repo:services/vision-service/tests/test_provenance.py` |
| DOD-WP-06 | PASS | The operable surfaces are:<br>- `python -m vision_service.provenance .` and `python -m vision_service.calibration .`, both run in CI;<br>- the calibration record with its parameters, fit partition and pinned report;<br>- reliability bins in the report. `repo:services/vision-service/calibrations/vision-sv-detector-platt/1.0.0.json` `repo:evidence/WP-VIS-005/eval/sv-calibration.json` |
| DOD-WP-07 | PASS | The training runbook has a WP-VIS-005 section. No ADR trigger: the existing v1 contract fields are bound as specified. The missing v1 model task for OOD is recorded as a limitation, not changed here. `repo:services/vision-service/training/README.md` |
| DOD-WP-12 | PASS | The calibration is stated to be SYNTHETIC (`vision-synthetic-sv@1`), not real/public held-out. Intervals are reported, including the wide upper ECE bound (0.093). Raw over-confidence is disclosed: mean 0.39 against 25 % correct. The serving baseline stays UNCALIBRATED. No package is promoted. `repo:evidence/WP-VIS-005/README.md` |

## Remaining acceptance

These stay at their owning gates:
- Real/public calibration and INSP-VIS-DATASET (BENCH-VIS-001).
- Serving the deep models and calibrated confidences in the worker (serving WP).
- MLflow promotion (WP-VDATA-004).
