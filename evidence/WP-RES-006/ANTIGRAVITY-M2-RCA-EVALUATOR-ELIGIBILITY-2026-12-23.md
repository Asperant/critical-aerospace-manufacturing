# Antigravity M2 cohorts: RCA evaluator eligibility audit

**Result:** not eligible as an `RCA-B1` labeled evaluator corpus. No evaluator cases, labels, split assignments, scores, or baseline evidence were produced.

## Inspected source

Local source directory:

`/srv/ailab/workspaces/asrin/campaign-control/antigravity/artifacts/WP-ML-003-m2-independent-cohorts-20261223`

The top-level `cohort-manifest.json` SHA-256 is `390275743fd525aa24cf01294a7161dc314bd577fdbe895de37f82024922833c`. It declares ten independently grouped cohorts, synthetic provenance, Core binding, and no Oracle data. The ten event exports each contain 28 events, for 280 total. Reproducible event-kind counts are:

| Event kind | Count |
|---|---:|
| `LOT_RELEASED` | 40 |
| `LOT_QUEUED` | 40 |
| `DISPATCH_ACCEPTED` | 40 |
| `DISPATCH_STARTED` | 40 |
| `PROCESS_COMPLETED` | 80 |
| `LOT_COMPLETED` | 40 |

Each cohort has the same event-kind profile. The source contains normal route and completion history only; it has no RCA cause labels, labeled genealogy exposure candidates, abnormal inspection evidence, or documented case adjudication. The current `cap.rca-case-set/v1` evaluator requires non-empty `ground_truth_causes` and genealogy exposure candidates. Inferring either from these histories would fabricate evaluation labels. Assigning a development or calibration split would also be premature because this source was produced for independent M2 history lineages, not as an RCA evaluator set.

## Permitted use and limits

These outputs remain valid synthetic, Core-bound history exports for their M2 lineage and pipeline checks. They are not relabeled as RCA cases and do not establish RCA-B1 performance. The audit does not alter the source exports, assign partitions, or create an evaluation `DatasetVersion`.

The existing rights-reviewed NASA technical document remains a documentary RAG source only; it is not a set of labeled manufacturing incidents. No eligible labeled RCA evaluator source was found in the already-reviewed campaign state.

## Reproduction

The counts above were computed by reading each `cohort-*/events.jsonl` JSONL row and counting `row["event"]["kind"]`; each cohort manifest and event file was separately SHA-256 checked against the values printed by the same audit command. The source artifact remains outside Git and was not copied into this repository.
