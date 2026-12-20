# WP-VDATA-004 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
The work was merged in five PRs: #564, #565, #567, #568 and #569. The last one is main `7a1df8c`.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist:<br>(1) **ModelPackage manifest format.** v2 binds the bytes digest, the DatasetVersion/split, the MLflow run and the committed training record. Packages are locked and immutable.<br>(2) **MLflow tracking and registry wiring.** `training/tracking.py` covers runs, attach and register.<br>(3) **Promotion procedure.** The append-only `PROMOTIONS.json` is checked by `vision_service.promotion`. Criteria are checked on a CALIBRATION/DEV selection report. The single interim entry is named and flagged. `repo:services/vision-service/src/vision_service/model_packages.py` `repo:services/vision-service/src/vision_service/promotion.py` `repo:services/vision-service/training/tracking.py` `repo:services/vision-service/model-packages/PROMOTIONS.json` `pr:564` `pr:569` |
| DOD-WP-02 | PASS | FR-VIS-015 REALIZED_BY points at model_packages.py, promotion.py and tracking.py. Coverage is IMPLEMENTED and evidence is EVIDENCE_PENDING. FR-ML-005, the Vision side: the observation contract requires `model_package_id` and `model_version`. The Prediction contract belongs to Asrın's AI WPs. `repo:traceability/trace_edges.yaml` `repo:services/vision-service/contracts/v1/inspection-observation.v1.schema.json` |
| DOD-WP-03 | PASS | All five PRs merged with the required checks green. On every merge SHA, ci, release and projectctl-full-regression succeeded. At `7a1df8c` these are runs 50623333914, 50623333830 and 50623333855. Vision tests at main: 309 passed. The 7 infra-dependent integration tests are **NOT_EXECUTED**: locally they stop on missing disposable PostgreSQL/NATS/S3, and CI `t1-integration` was path-scoped and skipped. They are not counted as passed. No quarantine applies. `repo:ci/flaky_tests.yaml` `repo:services/vision-service/tests/test_promotion.py` `pr:569` |
| DOD-WP-04 | PASS | Negative paths in `test_promotion.py` (TEST-VDATA-004-001) and `test_model_packages.py`. Each of these fails closed:<br>- unlocked, foreign or broken-lineage packages;<br>- failed parity;<br>- an evaluation sha mismatch;<br>- missing or unmet criteria;<br>- a duplicate promotion or a wrong `supersedes`;<br>- non-append edits to the register;<br>- an MLflow mirror mismatch;<br>- a selection report on the wrong partition, ONNX or split, or a missing one. `repo:services/vision-service/tests/test_promotion.py` |
| DOD-WP-06 | PASS | The operable surfaces are:<br>- `python -m vision_service.promotion .` (run in CI);<br>- `tracking.py register` with the `promoted` alias;<br>- the runbook sections for retraining, packaging and promotion.<br>Reproduction: all four retrains under MLflow reproduced 1.0.0 bitwise, with parity PASS. `repo:evidence/WP-VDATA-004/README.md` `repo:evidence/WP-VDATA-004/repro/sv-detect.json` |
| DOD-WP-07 | PASS | The 1.0.0 vs 1.1.0 comparison is recorded field by field: metrics, thresholds, hyperparameters, time, VRAM, ONNX size and parity (`compare/*.json`). The time error in the README was corrected. No ADR trigger: the manifest and promotion procedure are this WP's assigned deliverables. `repo:evidence/WP-VDATA-004/compare/ksdd2-detect.json` `pr:568` |
| DOD-WP-12 | PASS | SV results are reported as SYNTHETIC, not real/public held-out.<br>**FINAL_TEST exposure is disclosed.** Vision WPs measured FINAL_TEST before F3, and the first promotion's criteria were fixed after its FINAL numbers were known. That entry is now a named interim exception. Every later promotion is gated on CALIBRATION/DEV, and VDATA-005 adds a DEV partition.<br>The tracking server is a **local** MLflow 3.16.1, not the shared-host runtime. `repo:evidence/WP-VDATA-004/README.md` |

## Remaining acceptance

These stay at their owning gates under CHG-081:
- **Shared-host MLflow.** DEP-014 (DN-PLAT-INTEG → DN-RT-MLFLOW, Yavuz) is NOT_READY. DEP-055 (DN-RT-MLFLOW → DN-VIS-MODELS) requires the promotion to be recorded in the shared MLflow. Both are HARD/MILESTONE_EXIT. The promotion must be mirrored there once the runtime is healthy.
- **Infra-dependent integration tests.** The 7 tests need the disposable stack (t1-integration on main).
- **Serving.** Serving promoted packages is WP-VIS-007 (CHG-104).
- **Final model selection.** This is WP-VDATA-005 (CHG-105).
- **FBC-01 claims.** Claims on FINAL_TEST must disclose the exposure above.
