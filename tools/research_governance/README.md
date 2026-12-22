# Research partition and seed governance

This WP-RES-002 utility validates versioned research split and seed records,
reports exact entity/group overlap, and provides a fail-closed `FINAL_TEST`
access guard. It does not run experiments or certify a protocol freeze.

Run the deterministic record audit with:

```bash
python tools/research_governance/governance.py audit <records-directory>
```

The directory may contain `cap.split-manifest/v1` and `cap.seed-set/v1` JSON
records. Each split member names an entity, its partition, and every prohibited
group identity used by the lane. Seed values cannot repeat within or across the
three canonical namespaces (`DEV_SEEDS`, `CAL_SEEDS`, `FINAL_SEEDS`).

Consumers call `authorize_partition_access` before opening a partition. Final
access is permitted only for `FINAL_EVALUATION` and only when a frozen protocol
exactly binds the sealed split manifest, frozen final seed set and experiment
definition. The caller must load the freeze through its trusted protocol source;
this utility checks the record's content digest and bindings but does not approve
or authenticate a protocol freeze. All other operations against `FINAL_TEST`
fail closed.

`tools/research_governance/experiment_runner.py` (WP-RES-001) provides the
protocol-bound Experiment Runner CLI (`python -m research_governance.experiment_runner`)
and `execute_experiment_definition` API binding `ExperimentDefinition`,
`ReleaseManifest`, `EnvironmentManifest`, `HardwareProfile`, and immutable
`RunManifest` records while enforcing the `WP-RES-002` `FINAL_TEST` guard.
