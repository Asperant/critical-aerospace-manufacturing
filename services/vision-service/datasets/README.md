# Vision dataset catalog (WP-VDATA-001)

Governed records for every Vision dataset (FR-VIS-011, NFR-DATA-006). No dataset
bytes are stored here. Validation code: `vision_service.datasets`.

| Path | Content |
|---|---|
| `rights-register.json` | Candidate external sources with the licence status read on the official source. |
| `versions/<dataset_id>/<version>.json` | Immutable DatasetVersion records. |
| `index.json` | SHA-256 pin of every published record. |
| `cards/<dataset_id>-v<version>.md` | Dataset card per version, from `CARD_TEMPLATE.md`. |

## Check the catalog

    PYTHONPATH=services/vision-service/src:packages/artifacts/src:packages/contracts/src:packages/observability/src:packages/event-consumer/src \
      uv run --project ci --locked python -m vision_service.datasets services/vision-service/datasets

It prints the catalog report and exits non-zero with a field-only error when a
record is invalid. CI runs it in the step "Vision dataset catalog report (WP-VDATA-001)".

## Add a source to the rights register

1. Read the licence on the dataset's official page.
2. Record `licence_status`:
   - `VERIFIED` with the licence name only if the licence was actually read;
   - `NO_EXPLICIT_LICENCE` if the page was read but states none;
   - `UNVERIFIED` if the page could not be read.
3. Record what was read, where and when (`checked_on`, `checked_source`, `finding`).

Only `VERIFIED` sources can back a core (product) dependency.

## Publish a DatasetVersion

1. Write `versions/<dataset_id>/<n>.json` with every field of `vision.dataset-version/v1`:
   - PUBLIC: sources are rights-register ids, and `licence` matches the register.
   - SYNTHETIC: generator entrypoint, version, config and seeds; licence
     `PROJECT-OWNED-SYNTHETIC`.
2. Compute `content_hash` with `vision_service.datasets.content_hash`.
3. Add the record's SHA-256 to `index.json` under `<dataset_id>@<n>`.
4. Write the card from `CARD_TEMPLATE.md`.
5. Run the check above and the vision-service tests.

## Correct a published version

Never edit a published record; CI rejects a record that differs from its pin.
Publish a new version `n+1` with `parent_version: n` instead.

## Regenerate the synthetic SV dataset (WP-VDATA-003)

    PYTHONPATH=services/vision-service/src:packages/artifacts/src:packages/contracts/src:packages/observability/src:packages/event-consumer/src \
      uv run --project ci --locked python -m vision_service.synthetic \
      services/vision-service/datasets/versions/vision-synthetic-sv/1.json <empty-out-dir>

It refuses a record from another generator, a content-hash mismatch or a failed
validation report, and writes `images/`, `masks/`, YOLO `labels/`,
`annotations.json` and `MANIFEST.json` (SHA-256 per file). A different config or
generator version is a new DatasetVersion, never an edit of a published one.
