# WP-VIS-006 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
The analyzer, the IC-VIS-004/005 contracts, the policy record and the evidence were
merged in PR #529 (main `d963f44`).

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist.<br>(1) Spatial pattern analysis component: `vision_service.spatial` (aggregation, pattern classes, embedding, cross-component clustering).<br>(2) Cluster/pattern contracts: IC-VIS-004 `vision.defect-pattern.v1` and IC-VIS-005 `vision.defect-cluster.v1`, registered.<br>(3) Pattern evaluation cases: `training/patterns.py` and the FINAL_TEST report.<br>The taxonomy is bound to scenario truth on the evaluator side only. `repo:services/vision-service/src/vision_service/spatial.py` `repo:evidence/WP-VIS-006/README.md` `pr:529` |
| DOD-WP-02 | PASS | FR-VIS-010 REALIZED_BY points at the module, policy and evaluator. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for BENCH-VIS-001 and BENCH-RQ4-001. The note states the results are synthetic, including the cluster recall of 0/4. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #529 merged with all required PR checks green. On main `d963f44`, three runs succeeded: ci 50478461021, release 50478460943 and projectctl-full-regression 50478461115. The ci run executes the contract gate, TEST-VIS-006-001 and the SpatialPolicyVersion check. No quarantine applies. `pr:529` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | Negative paths are tested.<br>- Low-confidence or unlocalized candidates form no pattern.<br>- NOT_EVALUATED is never reported as no defect, and the schema enforces review.<br>- No clusters form from one component, a different place, class or world, or outside the window.<br>- RANDOM and no-defect maps are never clustered.<br>- Duplicate and foreign events, and single-member or RANDOM clusters, are rejected.<br>- 8 broken policy bindings fail closed. `repo:services/vision-service/tests/test_spatial.py` |
| DOD-WP-06 | PASS | The operable surfaces are:<br>- `python -m vision_service.spatial .`, run in CI;<br>- the policy record with its parameters, CALIBRATION selection and pinned report;<br>- per-image rows and the confusion matrix in the report. `repo:services/vision-service/spatial-policies/vision-sv-spatial/1.0.0.json` `repo:evidence/WP-VIS-006/eval/sv-spatial.json` |
| DOD-WP-07 | PASS | The contracts README documents both new contracts, and the training runbook has a WP-VIS-006 section. No ADR trigger: the contracts are the WP's assigned IC-VIS-004/005 deliverables. The single-view frame is recorded as a v1 limitation. `repo:services/vision-service/contracts/v1/README.md` `repo:services/vision-service/training/README.md` |
| DOD-WP-12 | PASS | Results are stated to be SYNTHETIC (`vision-synthetic-sv@1`), not real/public held-out. Parameters were chosen on CALIBRATION only. Intervals are reported: pattern accuracy 0.947 [0.877, 1.000]. Structured-pattern hallucination was 0/26. The weak cluster result (0/4 pairs) is kept as measured and not retuned on FINAL_TEST. A generator-truth ablation is reported apart from the main result. `repo:evidence/WP-VIS-006/README.md` |

## Remaining acceptance

These stay at their owning gates:
- Real/public and integrated pattern evaluation (BENCH-VIS-001, BENCH-RQ4-001).
- A larger recurrence set before any clustering-quality claim.
- Publishing DefectPattern/DefectCluster events from the serving worker (serving integration).
