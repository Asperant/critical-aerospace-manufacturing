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
`run --hardware-profile HP-ID [--workload-profile WP-ID]` binds an ACCEPTED
`tools/profiles` HardwareProfile whose host check is MATCH (record digest in
`hardware_profile_binding`) and a canonical WorkloadProfile (FR-PLAT-010). An
EnvironmentManifest with `environment_class` EVALUATION or DEMO, or the
`FINAL_TEST` partition, refuses to run without that binding, and also without
`--security-negative-report PATH`: a PASS report of
`ci/scripts/security_negative_suite.py run --report PATH` (WP-SEC-008) produced
from a clean tree at the same revision. Its digest is kept in
`security_negative_report`.

`python -m research_governance.reproduction ORIGINAL_RUN REPRO_RUN
[--require-non-owner]` (REPRO-NONOWNER-001) checks that a reproduction run
matches the original's identity fields, outputs and artifact digests, both
SUCCEEDED from a clean tree; the operator of each run is the OS owner of its
`run-manifest.json`, and `--require-non-owner` fails unless they differ.

# Read-only BaselineRun audit (WP-RES-006)

`baseline_audit.audit_baseline_run` checks a BaselineRun's schema and content
digest, its exact RunManifest identity/digest binding, DEV/CAL partition and
provenance fields, plus the size and SHA-256 of every referenced file. It does
not rerun the baseline, calculate metrics, or modify evidence. A `SUCCEEDED`
status is reported from the source artifact and is not inferred from integrity
validation.

Audit one or more existing run directories with the locked environment:

```bash
PYTHONPATH=tools uv run --project ci --locked python -m research_governance.baseline_audit \
  evidence/WP-RES-001/dev-cal-baselines-2026-12-22/runs/run-dep124-scheduler-dev-001 \
  evidence/WP-RES-001/dev-cal-baselines-2026-12-22/runs/run-dep124-scheduler-cal-001
```

Use `--expected-partition DEVELOPMENT` or `CALIBRATION` to require a specific
partition for every supplied directory. The schema rejects FINAL_TEST records.
