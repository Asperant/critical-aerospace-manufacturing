# Dataset card: kolektorsdd2 v1

| Field | Value |
|---|---|
| DatasetVersion | `kolektorsdd2@1` (record SHA-256 pinned in `index.json`) |
| Provenance class | PUBLIC (real industrial surface images; not aerospace, not NDT) |
| Source datasets | `kolektorsdd2` (rights register) |
| Licence and rights status | CC-BY-NC-SA-4.0, VERIFIED on the official page on 2026-12-07; non-commercial; ShareAlike |
| Core dependency admissible | yes: VERIFIED licence, external labels |
| Label provenance | EXTERNAL: `defect` when the upstream `_GT` mask has a non-zero pixel |
| Parent version | none |
| Modality and annotation schema | RGB PNG, about 230x630 px, with an upstream grayscale `_GT` mask; sample name `<upstream split>/<image id>`; sample sha256 covers image and mask |
| Samples and class distribution | 3335 images: 356 `defect`, 2979 `no_defect` (upstream train 246/2085, test 110/894) |
| Content hash | `7eb3a531162ec6e42eff2cca4b868ec8edf32e5456792a9618ce5f7dd321e3a3` |
| Generator (SYNTHETIC only) | not applicable |
| Split manifest | `kolektorsdd2-official@1`: upstream test kept as FINAL_TEST, sealed |
| Data location | not stored in the repository; official archive `KolektorSDD2.zip`, sha256 `edcdb486809b24f1d17b785e30c52fafc5999554dd5fe18ddf77b61ceb6f36a8`, imported with `python -m vision_service.public_import` |

## Import notes

- The archive has one exact byte duplicate, `train/10301 (copy).png` with its mask, and the import dropped it.
- The archive's `split_weakly_*.pyb` files are pickles and are not loaded.

## Intended use and limits

- Public held-out evaluation of defect classification and localization on its
  official test split.
- The images are commutator surfaces from one industrial product. They are not
  aerospace components or NDT data, and results are never described as either.
- The source exposes no part or lot identifier, so splits group by image.
- Non-commercial licence: no commercial use of the data or of models trained on it
  without the authors' permission.

## Citation

Bozic, Tabernik, Skocaj. Mixed supervision for surface-defect detection: from weakly
to fully supervised learning. Computers in Industry, 2021.
