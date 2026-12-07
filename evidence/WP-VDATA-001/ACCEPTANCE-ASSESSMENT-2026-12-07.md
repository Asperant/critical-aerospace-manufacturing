# WP-VDATA-001 DoD assessment

Accountable owner: Selman Özdemir. Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
Product records and code were merged in PR #307 (main `78f756a`). This PR adds the
catalog health report, its CI step and the runbook.

| Criterion | Result | Evidence |
|---|---|---|
| DOD-WP-01 | PASS | All three 04 deliverables exist: DatasetVersion records with provenance class SYNTHETIC/PUBLIC, the rights/licence status register, and the dataset card template. FR-VIS-011 and NFR-DATA-006 are implemented for Vision datasets: provenance class, source, version and rights status are mandatory and validated. Ambiguous-rights sources are excluded from core dependencies. `repo:services/vision-service/src/vision_service/datasets.py` `repo:services/vision-service/datasets/rights-register.json` `repo:services/vision-service/datasets/versions/vision-smoke-synthetic/1.json` `repo:services/vision-service/datasets/CARD_TEMPLATE.md` `pr:307` |
| DOD-WP-02 | PASS | FR-VIS-011 REALIZED_BY points at the implementation. Coverage is IMPLEMENTED. Evidence is EVIDENCE_PENDING, because its EVALUATION target (INSP-VIS-DATASET, BENCH-VIS-001) is outstanding; this is not overstated. NFR-DATA-006 (Asrın) is unchanged. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | PR #307 merged with all required checks green. On main `78f756a`: ci 47832566404, projectctl-full-regression 47832566072 and release 47832566209 succeeded at the first attempt. ci attempt 2 was started only to hold the live post-merge validation window. No quarantine applies (`ci/flaky_tests.yaml` has 0 entries). `pr:307` `repo:ci/flaky_tests.yaml` |
| DOD-WP-04 | PASS | 34 dataset tests cover these negative paths: edited published record; unpinned or missing version; dangling parent; unknown source; licence mismatch; ambiguous-rights and Oracle-derived data not core-admissible; URL as identity or location; SYNTHETIC/PUBLIC invariants; count, distribution and hash mismatches; an unverified source naming a licence; a failing catalog report; no value echo. `repo:services/vision-service/tests/test_datasets.py` |
| DOD-WP-06 | PASS | The catalog health surface `python -m vision_service.datasets` reports status, the NFR-DATA-006 metric `provenance_identified_percent`, provenance-class counts, rights-status counts and core-admissible versions. On failure it reports a field-only error and exits non-zero. CI runs it on every change. `repo:services/vision-service/src/vision_service/datasets.py` `repo:.github/workflows/ci.yml` |
| DOD-WP-07 | PASS | The operator actions are adding a source, publishing a version and correcting a version. They are documented in the runbook and the card template. No ADR trigger: this implements the approved 02 DatasetVersion semantics. `repo:services/vision-service/datasets/README.md` |
| DOD-WP-12 | PASS | The only DatasetVersion is the project-owned synthetic smoke set. Its card restricts it to the CPU smoke path, with no accuracy claim. No fixture is presented as milestone or evaluation evidence, and no public data is claimed as imported. `repo:services/vision-service/datasets/cards/vision-smoke-synthetic-v1.md` |

## Remaining acceptance

These are not claimed and stay at their owning gates:
- INSP-VIS-DATASET EVALUATION inspection and BENCH-VIS-001.
- Importing public datasets.
- SplitManifest (WP-VDATA-002).
- GDXray terms, which are still unread.
