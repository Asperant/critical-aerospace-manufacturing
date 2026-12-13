# WP-VIS-003 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
Models, mask artifact handling, tooling and evidence were merged in PR #447 (main `a35944e`).

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist. (1) Segmentation model and mask artifact handling: `vision-ksdd2-defect-segmenter@1.0.0` and `vision_service.masks` (`inspection_mask`, `png-mask/1`, referenced by `defects[].mask_artifact`). (2) Anomaly model and scoring: `vision-ksdd2-anomaly-patchcore@1.0.0`, fitted only on defect-free TRAIN images, so it is independent of the closed-set classifier. (3) Per-task evaluation results on the sealed FINAL_TEST. The 04 tasks are done: mask artifact storage and referencing; training and evaluation of segmentation against the F2 baseline; the classifier-independent anomaly path; and anomaly separability on held-out data (image AUROC 0.972 [0.955, 0.988], pixel AUROC 0.991). `repo:services/vision-service/src/vision_service/masks.py` `repo:evidence/WP-VIS-003/README.md` `pr:447` |
| DOD-WP-02 | PASS | FR-VIS-004 and FR-VIS-005 REALIZED_BY point at the code and packages. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for BENCH-VIS-001. The notes state that serving binding and UNKNOWN/OOD emission (WP-VIS-004) are outside this WP. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #447 merged with all required checks green. On main `a35944e`, ci 48782256090, projectctl-full-regression 48782256105 and release 48782256251 succeeded. The release run needed reruns: the `demo-runtime` provenance-signing step got HTTP 500 from the Sigstore transparency log, which was external and also hit the previous main commit. Attempt 5 succeeded. The ci run executes the ModelPackage lineage check over all five packages. No quarantine applies. `pr:447` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | Mask negative paths are tested: non-binary, colour and undecodable masks; wrong resolution; a mask of a mask; foreign provenance; changed context; tampered bytes that are never decoded. The package validator rejects an unknown task and an anomaly package without one `anomaly` score and a stated independence. Parity tolerances were fixed before the first run, and parity exits non-zero on any violation. `repo:services/vision-service/tests/test_masks.py` `repo:services/vision-service/tests/test_model_packages.py` |
| DOD-WP-06 | PASS | The operable surfaces are:<br>- the lineage check, run in CI;<br>- parity reports with verdicts and tolerances (segmentation: 0 differing mask pixels across 188,876; anomaly: identical C++ outputs);<br>- the operating threshold of each package and the partition it was chosen on;<br>- the C++ `segment` and `raw` modes. `repo:evidence/WP-VIS-003/parity/ksdd2-segment.json` `repo:evidence/WP-VIS-003/parity/ksdd2-anomaly.json` |
| DOD-WP-07 | PASS | The training runbook has a WP-VIS-003 section covering preparation, segmentation training, anomaly fit, evaluation and parity, and the environment is pinned. No ADR trigger: model choices are implementation decisions (04 card), and masks use the existing artifact store and contract field. `repo:services/vision-service/training/README.md` `repo:services/vision-service/training/requirements.txt` |
| DOD-WP-12 | PASS | KolektorSDD2 is reported as public, non-aerospace, non-NDT data. Licences are recorded per package: CC BY-NC-SA 4.0 training data, AGPL-3.0 YOLO, BSD-3-Clause torchvision backbone. Limiting results are reported: segmentation Dice 0.66 with wide intervals; 22 defective images missed by the anomaly model; a weak baseline pixel AUROC of 0.518. The aborted first segmentation run is disclosed. No package is promoted. `repo:evidence/WP-VIS-003/README.md` |

## Remaining acceptance

These stay at their owning gates:
- BENCH-VIS-001 final Vision evaluation.
- Serving integration of the models into the vision-service worker.
- UNKNOWN/OOD emission and ThresholdPolicyVersion (WP-VIS-004).
- MLflow registration and promotion (WP-VDATA-004, DEP-055).
- DEP-053 baselines EVALUATION_READY at milestone exit.
