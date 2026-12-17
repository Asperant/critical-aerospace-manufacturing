# DEP-048 producer prerequisite evidence

Date: 2026-12-17
Worktree: `integration/s7-facility-state`
Producer: WP-SIM-003 / `DN-SIM-OPSEM`
Change binding: CHG-088

## Predicate covered

The facility operational adapter accepts and preserves the caller's immutable
`KernelScenarioConfig` identity fields: `scenario_id`, `scenario_version`,
`seed`, `simulator_version`, `time_unit` and `horizon`. The facility adapter now
passes through the supplied scenario version and time unit. The producer test suite exercises
re-entrant routing and queues, failure/repair, planned maintenance, hold and
rework behavior, and deterministic replay.

This evidence covers only the producer capability required to start WP-SIM-007.
It does not claim a scenario registry, managed SeedSet, generated
ScenarioInstances/history export, WP-SIM-003 completion, or ML performance.

## Executed verification

Command:

```text
PYTHONPATH=services/manufacturing-simulator/src:services/manufacturing-core/src:packages/contracts/src uv run --project ci --locked pytest -q services/manufacturing-simulator/tests
```

Result after the producer and scenario-export changes: **569 passed in 14.38s**.

Static checks:

```text
uv run --project ci --locked ruff check services/manufacturing-simulator/src/manufacturing_simulator/scenario_library.py services/manufacturing-simulator/src/manufacturing_simulator/history_export.py services/manufacturing-simulator/src/manufacturing_simulator/operations/facility.py services/manufacturing-simulator/tests/test_scenario_library.py services/manufacturing-simulator/tests/test_ops_physical.py
uv run --project ci --locked ruff format --check services/manufacturing-simulator/src/manufacturing_simulator/scenario_library.py services/manufacturing-simulator/src/manufacturing_simulator/history_export.py services/manufacturing-simulator/src/manufacturing_simulator/operations/facility.py services/manufacturing-simulator/tests/test_scenario_library.py services/manufacturing-simulator/tests/test_ops_physical.py
uv run --project ci --locked pyright services/manufacturing-simulator/src/manufacturing_simulator/scenario_library.py services/manufacturing-simulator/src/manufacturing_simulator/history_export.py
```

Results: **Ruff passed, all five files are formatted, and Pyright reported 0 errors.**

## CHG-023 owned-scope provenance refresh

The WP-SIM-007 repository pointer changed the shared WBS blob digest. Before
refreshing the whole-file provenance digest in
`project_control/merged_external_bindings.yaml`, the canonical owned-scope
projection was compared at `origin/main` and this PR head for both affected
bindings:

- WP-UI-001: unchanged at
  `7a094c05891133311faaee660daceacd072af0e4e9cbdaa94d55ca536e5d8208`.
- WP-EVT-002: unchanged at
  `49fe84a278639d83013048011b417ba0c2857e4566a91b226a93d930fd6855b7`.

The bindings' identities, owners, scope digests, requirements and binding
paths were preserved. Only the `docs/04_Work_Breakdown_Structure.md` SHA-256
provenance pin changed to the current canonical blob under CHG-088/CHG-023.

The complete test output is the local executed command result for this
integration worktree. Required PR CI and current-main/post-merge evidence remain
separate acceptance gates.
