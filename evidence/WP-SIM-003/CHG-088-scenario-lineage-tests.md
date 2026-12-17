# CHG-088 ScenarioInstance producer tests

Date: 2026-12-17
Scope: WP-SIM-003 additive ScenarioInstance producer contract only.

## Executed verification

- `PYTHONPATH=services/manufacturing-simulator/src:services/manufacturing-simulator/tests .venv/bin/pytest -q services/manufacturing-simulator/tests` — 574 passed.
- Ruff on the changed Simulator producer, exports, and test module — passed.
- `projectctl validate` — passed.
- `cap_trace validate --base origin/main` — passed; 306 requirements and 3,296 edges.
- `cap_trace drift --strict` — no drift between trace registry and RTM §17.
- `projectctl startability WP-SIM-003` — STARTABLE.

The new tests execute the actual deterministic Simulator kernel, validate the
generated `simulator.scenario-instance.v1` document against its JSON Schema, compare
repeat-run history and replay digests, and reject unfrozen inputs, an unlisted seed,
a non-PRIMARY branch, and mutated scenario definition content. The generated test
facility comes from the existing Simulator mechanics test fixture. These tests prove
producer behavior and contract wiring only; they are not a canonical project scenario,
DEP-048 readiness evidence, dataset, or model-performance result.

## Readiness disposition

DEP-048 remains `NOT_READY`. The repository has no governed canonical scenario catalog
or project-level ScenarioVersion/SeedSet artifact yet, and this WP-SIM-003 slice does
not create consumer-owned scenario catalog or partition/export artifacts. Do not use
this test evidence alone to transition the dependency to READY.
