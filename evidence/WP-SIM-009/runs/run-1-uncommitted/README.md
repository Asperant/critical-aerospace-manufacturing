# WP-SIM-009 run 1 (uncommitted source): exploratory ABSTRACT_TEST

Local abstract exploratory checks only. No EvidenceID, no benchmark acceptance, no DONE claim.

## Artifacts (byte-identical copies of the original run output)

| File | Bytes | SHA-256 |
| --- | --- | --- |
| `report.json` | 86213 | `47c5476359496752945b06c0b629adcc34659d0944f5f5ea51e70d279acfaeba` |
| `events.jsonl.gz` | 3284522 | `c3e2e95dcaa5ba177c3d6d77f0c7bce999f9d6cffb89c2862d0087ab880a621f` |

## Identity (from `report.json`)

- Run id: `WP-SIM-009-ABSTRACT_TEST-20261223-f45d1316`
- Started / finished: `2026-12-23T20:54:30.126495+00:00` / `2026-12-23T20:54:53.919314+00:00`
- Source base: `f45d13163012d4cf870698b0464207622ea8aff2`, `package_dirty: true`
- Package digest: `948cca4c5f4fe0ac26b5616c5cd7159852d6d1be0b99c293ab178b71f70caa98`
  (the `*.py` files under `services/manufacturing-simulator/src/manufacturing_simulator`)
- Simulator `opsem-1`, evaluator `wp-sim-009/1.0.0`
- Python `3.11.16`, NumPy `2.4.6`, `Linux-7.0.0-43-generic-x86_64-with-glibc2.43`
- `environment_id: null`, `release_manifest_id: null`

Command used from `/srv/ailab/workspaces/batuhan/worktrees/WP-SIM-009` (console output
was observed in-session but not stored as a log artifact):

    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$PWD/ci:$PWD/ci/scripts:$PWD/services/manufacturing-simulator/src:$PWD/packages/observability/src" \
    /srv/ailab/workspaces/batuhan/worktrees/WP-SIM-006-observation-main-refresh/ci/.venv/bin/python \
      -m manufacturing_simulator.realism --run-id WP-SIM-009-ABSTRACT_TEST-20261223-f45d1316 \
      --report /srv/ailab/workspaces/batuhan/tasks/WP-SIM-009/realism-run-20261223/report.json \
      --raw /srv/ailab/workspaces/batuhan/tasks/WP-SIM-009/realism-run-20261223/events.jsonl.gz

## Outcome

- `result: null`; `exploratory_outcome: CHECKS_MET_WITH_LIMITATIONS`; `EXPLORATORY_ABSTRACT_TEST`
- Realism level `RL-0`; RL-3, BENCH-SIMVAL-001 and DEP-049: `NOT_MET`
- `CHECKS_MET`: V-MICRO-01..06, RV-01, 03, 04, 05, 07, 08, 12, 13
- `CHECKS_MET_WITH_LIMITATIONS`: RV-02, 06, 09, 10, 11, 15
- `UNSUPPORTED`: RV-14

Interval, bootstrap and seed choices are exploratory; no canonical RL-3 threshold,
warm-up or bootstrap procedure is frozen. Per-case limitations are in `report.json`.

## Source validation already run (same package digest)

Using the existing CI virtual environment, with `PYTHONPATH` covering `ci`, `ci/scripts`,
the simulator source and the observability source:

- simulator package pytest: 678 passed, exit 0
- Ruff check and `ruff format --check` (realism package and `test_realism.py`): exit 0
- Pyright (simulator configuration): 0 errors, exit 0

These are summaries; no test log is stored in this directory.
