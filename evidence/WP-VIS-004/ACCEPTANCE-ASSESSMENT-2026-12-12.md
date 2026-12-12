# WP-VIS-004 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
The open-set rule, the ThresholdPolicyVersion, the OOD ModelPackage, tooling and
evidence were merged in PR #450 (main `92a56ff`).

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist.<br>(1) OOD detection component: `vision-sv-ood-knn@1.0.0`, a kNN embedding distance. Its scoring is in `training/ood.py`.<br>(2) ThresholdPolicyVersion artifact: `threshold-policies/vision-sv-open-set/1.0.0.json` (`vision.threshold-policy/v1`), versioned apart from the models.<br>(3) UNKNOWN routing to human review: `open_set.decide` and `review_required` route every decision except KNOWN_CLASS to review, and the policy's `review_routing` is checked.<br>The 04 tasks are done: OOD scoring is selected and implemented; both thresholds are calibrated on CALIBRATION only; the policy is versioned and bound to a pinned FINAL_TEST report.<br>UNKNOWN semantics for UI/RCA are fixed at the InspectionObservation v1 boundary those consumers read: `open_set_decision`, `class_label` null for UNKNOWN, and `review_required`. All four decisions are tested against the registered contract. Rendering and RCA use belong to the consumer WPs. `repo:services/vision-service/src/vision_service/open_set.py` `repo:evidence/WP-VIS-004/README.md` `pr:450` |
| DOD-WP-02 | PASS | FR-VIS-006 REALIZED_BY points at the module, policy, package and training code. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for BENCH-VIS-001 and BENCH-RQ4-001. The note states the evaluation is synthetic only. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #450 merged with all required checks green. On main `92a56ff`, ci 48974864293, projectctl-full-regression 48974864363 and release 48974864268 succeeded on their first attempt. The ci run executes the ModelPackage lineage check (6 packages) and the new ThresholdPolicyVersion binding check. No quarantine applies. `pr:450` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | Negative paths are tested.<br>- The contract rejects a class label on UNKNOWN, and `candidate_fields` refuses a known decision without a label.<br>- The policy loader rejects: a wrong location or rule; a missing field; swapped, missing or wrong-task models; a FINAL_TEST or unknown calibration split; thresholds differing from the report; review routing that skips review; a tampered report hash; and a non-object threshold block.<br>- The package validator rejects `ood_detection` without held-out unknowns.<br>- A test replays every FINAL_TEST row through the committed policy and reproduces the reported decisions. `repo:services/vision-service/tests/test_open_set.py` `repo:services/vision-service/tests/test_model_packages.py` |
| DOD-WP-06 | PASS | The operable surfaces are:<br>- `python -m vision_service.open_set .`, run in CI;<br>- the policy record, with thresholds, calibration partition and pinned report;<br>- the parity report: max torch-vs-ORT 1.5e-7, ORT vs C++ identical, PASS;<br>- the C++ `raw` mode for the OOD ONNX. `repo:evidence/WP-VIS-004/parity/sv-ood.json` `repo:services/vision-service/threshold-policies/vision-sv-open-set/1.0.0.json` |
| DOD-WP-07 | PASS | The training runbook has a WP-VIS-004 section for fit, evaluate and parity. No ADR trigger: the 02 open-set rule and Model/Threshold Separation are implemented as specified, and the policy record is the 02 ThresholdPolicyVersion. `repo:services/vision-service/training/README.md` |
| DOD-WP-12 | PASS | The evaluation is stated to be SYNTHETIC (`vision-synthetic-sv@1`), not real/public held-out. The perfect OOD separation is labelled a mechanism check, because SV-10 is distinct by construction. Limiting results are reported: 3 known spots fall to LOW_CONFIDENCE_REVIEW, and 2 unknowns get a `scratch` label but are still routed to review. Hashes changed after the run are disclosed (formatting; loader checks only). The package is not promoted. `repo:evidence/WP-VIS-004/README.md` |

## Remaining acceptance

These stay at their owning gates:
- Real/public OOD evaluation in BENCH-VIS-001, and BENCH-RQ4-001.
- Binding of the policy and OOD model into the vision-service worker (serving WP).
- UI and RCA consumption of the decisions (consumer WPs).
- MLflow registration and promotion (WP-VDATA-004).
- DEP-054 COMPONENT_READY at milestone exit.
