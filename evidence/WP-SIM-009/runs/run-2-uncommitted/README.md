# WP-SIM-009 run 2 (uncommitted source): exploratory ABSTRACT_TEST

Local abstract exploratory checks only. No EvidenceID, no benchmark acceptance, no DONE claim.
Run after the final source change (CLI same-path guard). `run-1-uncommitted` is kept unchanged
and predates that change.

## Artifacts (byte-identical copies of the original run output)

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `report.json` | 86213 | `1e856b8460d1c4a0bb47186e9d036b778f3f441f2c026f6b98658ea4b04a3a54` |
| `events.jsonl.gz` | 3284522 | `68fe5a1d552fdd4cb6d4d4c05c8e3b5ebd457dcd62058587c09e3800440cb373` |

## Identity (from `report.json`)

- Run id: `WP-SIM-009-ABSTRACT_TEST-20261224-f45d1316`
- Started / finished: `2026-12-23T21:05:05.040732+00:00` / `2026-12-23T21:05:28.433911+00:00`
- Source base: `f45d13163012d4cf870698b0464207622ea8aff2`, `package_dirty: true`
- Package digest: `1c3e5b21f534ee7a7b6bd072028e6150d191867863b23d392c880e8b2a9867d7`
  (the `*.py` files under `services/manufacturing-simulator/src/manufacturing_simulator`;
  recomputed from the checkout when these files were copied: match)
- Simulator `opsem-1`, evaluator `wp-sim-009/1.0.0`
- Python `3.11.16`, NumPy `2.4.6`, `Linux-7.0.0-43-generic-x86_64-with-glibc2.43`
- `environment_id: null`, `release_manifest_id: null` (no EnvironmentManifest, no ReleaseManifest)

## Command

CI virtual environment:
`/srv/ailab/workspaces/batuhan/worktrees/WP-SIM-006-observation-main-refresh/ci/.venv`

The command line below is the command used for the run. The console output was observed
in the active session but is not stored as a log artifact.

    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$PWD/ci:$PWD/ci/scripts:$PWD/services/manufacturing-simulator/src:$PWD/packages/observability/src" \
    /srv/ailab/workspaces/batuhan/worktrees/WP-SIM-006-observation-main-refresh/ci/.venv/bin/python \
      -m manufacturing_simulator.realism --run-id WP-SIM-009-ABSTRACT_TEST-20261224-f45d1316 \
      --report /srv/ailab/workspaces/batuhan/tasks/WP-SIM-009/realism-run-20261224/report.json \
      --raw /srv/ailab/workspaces/batuhan/tasks/WP-SIM-009/realism-run-20261224/events.jsonl.gz

Working directory: `/srv/ailab/workspaces/batuhan/worktrees/WP-SIM-009`.

## Outcome

- `result: null`; `exploratory_outcome: CHECKS_MET_WITH_LIMITATIONS`; `EXPLORATORY_ABSTRACT_TEST`
- Realism level `RL-0`; RL-3, BENCH-SIMVAL-001 and DEP-049: `NOT_MET`
- `CHECKS_MET`: V-MICRO-01..06, RV-01, 03, 04, 05, 07, 08, 12, 13
- `CHECKS_MET_WITH_LIMITATIONS`: RV-02, 06, 09, 10, 11, 15
- `UNSUPPORTED`: RV-14
- `validation_failures: []`, `reference_comparisons: []`

Compared with run 1, the decompressed event stream is identical and the report differs only
in run id, timestamps, package digest and raw-artifact hash. This is a same-owner, same-host
repeat, not REPRO-NONOWNER-001.

## Limitations

- No approved calibration or validation reference set, ParameterRegistry or literature source;
  no reference or distribution comparison.
- No serialized components in the operational model (RL-1 concept).
- Cold-start terminating runs only; no steady-state or Little's Law claim; no warm-up excluded.
- Sensitivity is one-factor paired arms; no structured multi-factor design.
- Interval, bootstrap and seed choices are exploratory, not canonical RL-3 thresholds.
- No governed ReleaseManifest or EnvironmentManifest identity.
- RV-02: no WorkCenter entity; the trace is lot, visit and equipment.
- RV-06: arrival variability only; processing time has no dispersion parameter.
- RV-09: maintenance restores health only; no failure-risk benefit is modelled.
- RV-10: rework runs only from an injected directive.
- RV-11: simulator baselines only; no scheduler-service plan or ScheduleValidator.
- RV-14 (unsupported): a process tool cannot cause a later inspection failure, and no Oracle or
  Vision observation consumer contract exists. Owner: Batuhan Kaya with Selman Özdemir.
- RV-15: the disruption is a planned outage of both mills, not a failure.
- Not claimed: RL-3 calibration, RL-4 or real-factory validation, BENCH-SIMVAL-001, E2E-01,
  REPRO-NONOWNER-001, or a strong RQ-2 claim.
