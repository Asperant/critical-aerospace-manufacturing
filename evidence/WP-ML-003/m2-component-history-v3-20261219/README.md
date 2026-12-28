# M2 profile candidate for component history v3

This is a consumer-side candidate profile for the exact scenario in the merged
WP-SIM-007 component export. Its mean work value is sourced from
`CORE_BOUND_HISTORY_OPERATION_TICKS = 4` in the producer scenario module. It is
not a measured factory duration and is not a training or performance claim.

The profile is held pending because current-main `load_history_v3_export()`
rejects the producer bundle: `manifest.scenario.config_sha256` lacks the
`sha256:` prefix required by the v3 schema. No M2 dataset, split, training run,
MLflow registration, evaluation, or promotion was created from this bundle.
The earlier M1 evidence and the older exploratory M2 artifacts remain intact.

## Exact consumer verification (2026-12-22)

On current main revision `b3e55508df35c496faf08c118046363ac52690c9`, the v3 consumer was run against the unchanged producer export. `load_history_v3_export()` returned `V3_SCHEMA_REJECTED`. The schema path is `scenario.config_sha256`; the producer value is a bare 64-character digest, while the v3 schema requires the `sha256:` prefix. The exact source manifest, event stream, eligibility assessment and candidate-profile digests plus the validation result are recorded in `consumer-loader-verification-2026-12-22.json`.

No data was normalized, no M2 DatasetVersion or SplitManifest was built, and no training or MLflow attempt was made. Existing code has strict loader, binding checks, dataset construction, split generation, baseline evaluation and model packaging; this source cannot reach those stages until the producer emits a schema-valid export. The user-owned producer change remains required.
