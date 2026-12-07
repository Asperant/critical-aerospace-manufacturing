# WP-VDATA-003 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
The generator was merged in PR #316 (main `d803ff0`). This PR publishes its
DatasetVersion, card, runbook and FR-VIS-011 trace.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist. (1) Synthetic generator with versioned parameters: `SPEC` under `vision-synthetic-sv/1`. (2) Generated DatasetVersion `vision-synthetic-sv@1`: 400 images, 40 per family SV-01..SV-10, bound to source commit `d803ff0`. (3) Generator documentation: module docstring, card and runbook. The three 04 tasks are done: parameter space, seed control (master seed plus SHA-256 sub-seeds), and a validation report showing every named Vision mode is exercised. `repo:services/vision-service/src/vision_service/synthetic.py` `repo:services/vision-service/datasets/versions/vision-synthetic-sv/1.json` `repo:services/vision-service/datasets/cards/vision-synthetic-sv-v1.md` `pr:316` |
| DOD-WP-02 | PASS | FR-VIS-011 REALIZED_BY includes `synthetic.py`. Coverage is IMPLEMENTED. Evidence stays EVIDENCE_PENDING for the EVALUATION target (BENCH-VIS-001), which is not overstated. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #316 merged with all required checks green. On main `d803ff0`, ci 47861062333, projectctl-full-regression 47861062405 and release 47861062751 all succeeded. The ci rerun only holds the post-merge validation window. No quarantine applies (`ci/flaky_tests.yaml` has 0 entries). `pr:316` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | 16 generator tests and the catalog tests cover these negative paths: a box that is not tight on its mask; a missing family and its unexercised mode; a relabelled sample changing its digest; invalid configs; export into a non-empty directory. The catalog regenerates `vision-synthetic-sv@1` and checks its content hash on every CI run. `repo:services/vision-service/tests/test_synthetic.py` `repo:services/vision-service/tests/test_datasets.py` |
| DOD-WP-06 | PASS | The operable surface is `python -m vision_service.synthetic <record> <out-dir>`. It emits the SyntheticDataValidationReport (status, lifecycle state, families, element classes, modes, failures). It exits non-zero on a foreign record, a content-hash mismatch or a failed validation. The catalog health report lists the new version. `repo:services/vision-service/src/vision_service/synthetic.py` `repo:services/vision-service/datasets/README.md` |
| DOD-WP-07 | PASS | The regeneration and export procedure is in the dataset runbook. No ADR trigger: this implements the approved S1 lane and SV-01..SV-10 families. `repo:services/vision-service/datasets/README.md` |
| DOD-WP-12 | PASS | The card labels the set SYNTHETIC and balanced by design, not an operational prevalence. It keeps SV-10 out of training. Synthetic results are never presented as public or real held-out results. No evaluation claim is made. `repo:services/vision-service/datasets/cards/vision-synthetic-sv-v1.md` |

## Remaining acceptance

These are not claimed and stay at their owning gates:
- BENCH-VIS-001 and synthetic-to-real transfer evaluation.
- Leakage and distribution checks, human review and sealing (WP-VDATA-002 and the lifecycle states after DOMAIN_VALIDATED).
