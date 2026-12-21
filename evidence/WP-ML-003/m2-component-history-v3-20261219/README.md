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
