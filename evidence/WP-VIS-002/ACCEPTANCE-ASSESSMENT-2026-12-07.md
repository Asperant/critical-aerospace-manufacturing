# WP-VIS-002 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
Models, packages, tooling and evidence were merged in PR #323 (main `3910924`).

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist. (1) Classification model and ModelPackage: `vision-ksdd2-defect-classifier@1.0.0`. (2) Localization models and ModelPackages: `vision-ksdd2-defect-detector@1.0.0`, `vision-sv-defect-detector@1.0.0`. (3) Per-task evaluation results on the sealed FINAL_TEST partitions. The 04 tasks are done: baseline (F2) before the deep models; training and evaluation on DatasetVersion plus SplitManifest; per-class metrics with no single accuracy headline; packages with dataset and experiment lineage. The owner's choices are met: Ultralytics YOLO, ONNX export, and ONNX Runtime C++ inference with a parity test. `repo:services/vision-service/model-packages/vision-ksdd2-defect-detector/1.0.0/package.json` `repo:evidence/WP-VIS-002/README.md` `pr:323` |
| DOD-WP-02 | PASS | FR-VIS-002 and FR-VIS-003 REALIZED_BY point at the packages and code. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for BENCH-VIS-001, and the notes state that the serving binding is the serving WP. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #323 merged with all required checks green. On main `3910924`, ci 47882463602, release 47882463623 and projectctl-full-regression 47882463563 succeeded. The ci run executes the new step "Vision ModelPackage lineage check (WP-VIS-002)". No quarantine applies. `pr:323` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | The package validator rejects each broken lineage link: promoted flag, location, unpinned dataset, unsealed split, FINAL digest, licence, foreign or altered evaluation report, task, missing field, failed parity. Parity is a negative gate (exit non-zero on tolerance violation), and the failed first parity run is kept. `repo:services/vision-service/tests/test_model_packages.py` `repo:evidence/WP-VIS-002/parity/ksdd2-detect-run1-single-tolerance-FAIL.json` |
| DOD-WP-06 | PASS | The operable surfaces are:<br>- the lineage check `python -m vision_service.model_packages .`, run in CI;<br>- parity and evaluation reports with explicit verdicts and tolerances;<br>- each package's operating threshold and the partition it was chosen on. `repo:services/vision-service/src/vision_service/model_packages.py` `repo:evidence/WP-VIS-002/parity/ksdd2-detect.json` |
| DOD-WP-07 | PASS | The training, export, C++ build, parity and evaluation procedure is in the training runbook, and the environment is pinned. No ADR trigger: the model family is an implementation decision (04 card), and the C++ part is a stand-alone inference tool, not a new service. `repo:services/vision-service/training/README.md` `repo:services/vision-service/training/requirements.txt` |
| DOD-WP-12 | PASS | Public (KolektorSDD2) and synthetic results are reported separately. Neither is described as aerospace or NDT data. The non-commercial training-data licence and the AGPL model-code licence are recorded per package. Negative and limiting results are reported: baseline AP50 0; imprecise box extents; 21 missed defective images; small synthetic class supports. No package is promoted. `repo:evidence/WP-VIS-002/README.md` |

## Remaining acceptance

These stay at their owning gates:
- BENCH-VIS-001 final Vision evaluation.
- Serving integration (DEP-060).
- MLflow registration and promotion, plus object-store publication of the ONNX artifacts (WP-VDATA-004, DEP-055).
- DEP-053 baselines EVALUATION_READY at milestone exit.
