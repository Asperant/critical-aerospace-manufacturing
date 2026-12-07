# Dataset card: vision-synthetic-sv v1

| Field | Value |
|---|---|
| DatasetVersion | `vision-synthetic-sv@1` (record SHA-256 pinned in `index.json`) |
| Provenance class | SYNTHETIC (S1 independent procedural, no third-party parent content) |
| Source datasets | none (project-owned synthetic) |
| Licence and rights status | PROJECT-OWNED-SYNTHETIC |
| Core dependency admissible | yes: no external source, synthetic labels |
| Label provenance | SYNTHETIC (generator truth of what was drawn; not a process root cause) |
| Parent version | none |
| Modality and annotation schema | 8-bit grayscale PNG, 256x256. Image label = ScenarioFamily; per element a class (`spot`, `scratch`, `ring`, `unknown_pattern`) and an exact box; one binary mask per image |
| Samples and class distribution | 400 images: 40 of each family SV-01..SV-10 (balanced by design, not an operational prevalence) |
| Content hash | `8c17132c2345608de4da858a34e203d205eafaa029377c6cc45dcef130b0b1de` |
| Generator (SYNTHETIC only) | `vision_service.synthetic.generate`, `vision-synthetic-sv/1`, `{master_seed: 20261207, per_family: 40, size: 256}`, SHA-256 per-sample sub-seeds |
| Split manifest | none (WP-VDATA-002) |
| Data location | not stored; `python -m vision_service.synthetic <record> <out-dir>` regenerates it, checks the content hash and writes images, masks, YOLO labels and a file manifest |

## Families

SV-01 normal, SV-02 single localized defect, SV-03 multiple local defects, SV-04
spatial cluster, SV-05 ring-like, SV-06 scratch-like, SV-07 mixed, SV-08 low-contrast,
SV-09 acquisition noise without a defect, SV-10 unknown/OOD pattern.

## Intended use and limits

- Integration, product execution and Vision-mode coverage (classification,
  localization, segmentation, anomaly, OOD/unknown, spatial pattern).
- SV-10 and its `unknown_pattern` class are outside the training taxonomy; splits
  must keep them out of training.
- Procedural texture and geometry; not a model of any real aerospace component or
  NDT modality. Results on this set are synthetic results and are never reported as
  public or real held-out results.
- PNG bytes depend on the pinned CI Python/zlib build.

## Citation

None (project-owned).
