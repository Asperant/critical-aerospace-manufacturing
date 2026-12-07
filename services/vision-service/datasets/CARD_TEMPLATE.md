# Dataset card: <dataset_id> v<version>

Copy this template to `cards/<dataset_id>-v<version>.md` when a DatasetVersion is
published. Every value must match `versions/<dataset_id>/<version>.json`; the record,
not the card, is authoritative.

| Field | Value |
|---|---|
| DatasetVersion | `<dataset_id>@<version>` (record SHA-256 pinned in `index.json`) |
| Provenance class | SYNTHETIC or PUBLIC (FR-VIS-011) |
| Source datasets | rights-register `source_id`s, or "none (project-owned synthetic)" |
| Licence and rights status | from `rights-register.json`, with the date checked |
| Core dependency admissible | yes / no (`core_dependency_admissible`) and why |
| Label provenance | EXTERNAL / HUMAN_REVIEWED / SYNTHETIC / ORACLE_DERIVED |
| Parent version | `<dataset_id>@<n>` or none |
| Modality and annotation schema | |
| Samples and class distribution | |
| Content hash | |
| Generator (SYNTHETIC only) | entrypoint, version, config, seeds |
| Split manifest | SplitManifest reference (WP-VDATA-002) or none |
| Data location | where the bytes are kept; never a mutable URL as identity |

## Intended use and limits

- What this version may be used for (smoke, training, evaluation, public-benchmark claim).
- Domain statement: what the data is and is not. Public industrial data is not
  aerospace factory data; synthetic data is never reported as real or public held-out data.
- Known biases, gaps and quality issues (integrity is not quality, SC-N11).

## Citation

Required citation for external sources, as stated by the source.
