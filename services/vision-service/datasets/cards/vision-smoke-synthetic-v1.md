# Dataset card: vision-smoke-synthetic v1

| Field | Value |
|---|---|
| DatasetVersion | `vision-smoke-synthetic@1` (record SHA-256 pinned in `index.json`) |
| Provenance class | SYNTHETIC |
| Source datasets | none (project-owned synthetic) |
| Licence and rights status | PROJECT-OWNED-SYNTHETIC |
| Core dependency admissible | yes: no external source, synthetic labels |
| Label provenance | SYNTHETIC (planted-defect ground truth) |
| Parent version | none |
| Modality and annotation schema | 8-bit grayscale PNG, 512x512; image label `defect` / `no_defect` |
| Samples and class distribution | 8 images: 4 `defect`, 4 `no_defect` |
| Content hash | `4a5a82b2233ec6c6db110e10a0596305b938f3d90dafeab187569e7b5a791eff` |
| Generator (SYNTHETIC only) | `vision_service.smoke.sample`, `smoke-sample/1`, `{count: 8, size: 512}`, numpy `default_rng(1000 + index)` |
| Split manifest | none |
| Data location | not stored; regenerated deterministically and checked against the content hash in CI |

## Intended use and limits

- The WP-VIS-008 CPU smoke path only. It carries no accuracy claim and is not a
  training or evaluation set.
- Gaussian-noise texture with one planted bright bar defect; not a model of any
  real surface, aerospace component or NDT modality.

## Citation

None (project-owned).
