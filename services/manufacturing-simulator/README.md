# Simulator deterministic kernel — WP-SIM-001

Custom Python discrete-event kernel (no external DES framework): a heapq
future-event queue, a monotonic integer clock, named seeded NumPy random streams
and kernel-local scenario initialization. Simulator-owned; output is simulation
data and every record carries `SIMULATION` provenance.

- Time is a local integer count of the declared unit (microseconds) from run
  start. It is not wall-clock time and not a cross-service unit.
- Events order by `(time, insertion sequence)`: equal-time events are FIFO,
  including events a handler inserts at the current time.
- Streams (`arrival`, `processing`, `failure`, `repair`, `quality`, `inspection`,
  plus the architecture-named `telemetry`, `transport`) are `PCG64` generators
  seeded from `SeedSequence(master_seed, spawn_key=(fixed stream id,))`. A stream
  depends only on the master seed and its fixed id, never on lookup order or
  global state. Replay guarantees hold for the pinned NumPy version only.
- A handler exception fails the run (fail-stop). There is no retry, no resume and
  no rollback of the handler's partial mutation.
- `KernelScenarioConfig` is a minimal local fixture shape, **not** the canonical
  ScenarioDefinition. No Core contract field is consumed, and nothing here
  mutates Core state, persists data, or opens an endpoint.

Not in this package: manufacturing operation semantics, scheduling, Core
integration, snapshot/fork/persistence, a replay service and the Oracle.

Run from the repository root (`ci/README.md` T0 section):

    uv run --project ci python -m pytest -c services/manufacturing-simulator/pyproject.toml \
      services/manufacturing-simulator/tests -q -p pytest_quarantine
    uv run --project ci pyright --project services/manufacturing-simulator/pyrightconfig.json

The tests use an opaque toy scenario. They check kernel mechanics only and are
not AV-SCEN-01, E2E-01 or BENCH-SIMVAL-001 evidence.

## Replay and event-sequence hash (WP-SIM-002)

`replay(spec, handlers)` runs a `ReplaySpec` (scenario, explicit initial local state,
horizon, positive event budget, and a `ReplayIdentity` of source, handler bundle,
NumPy and RNG) once in a **fresh** kernel. `handlers` is a factory called once per
replay, so no handler state or world is shared. A new execution is labelled with the
runtime that really ran it: a declared NumPy or RNG identity that this process does not
run raises `IncompatibleRuntimeError`, and the input is canonicalized, before the
factory is called. `source_id` and `handler_bundle_id` are caller-declared labels, not
attested. Nothing is retried; a failing handler raises `ReplayExecutionError` and never
yields a result.

A `ReplayResult` is validated whenever it is constructed, decoded from JSON or compared,
independently of its digests: format, field types, execution order (strictly increasing
`(time, sequence)`, unique sequences), and the clock, queue and termination relationships
of a real run. An impossible result raises `CanonicalizationError` and is never compared;
duplicate JSON keys are rejected too.

`compare` returns `INCOMPATIBLE_INPUT` (different identity or input: not evidence of
nondeterminism), `EVENT_MISMATCH`, `STATE_MISMATCH`, `PARTIAL_MATCH` or `MATCH`. Only a
complete run can be `MATCH`: queue empty, or the declared horizon reached. Two equal runs
that both stopped at their event budget are `PARTIAL_MATCH`, an equal prefix of an
incomplete run, and are not accepted (`ReplayComparison.accepted` is false).
`check_determinism` replays twice and compares.

Digests are SHA-256 over canonical, type-tagged, versioned bytes
(`sim-replay-hash/1`, documented in `serialization.py`): finite floats as `float.hex`,
`-0.0` distinct from `0.0`, event order preserved, `correlation_id`, `provenance` and
exception text excluded, `FAILED` records rejected. The final-state digest covers the
clock, local state, next insertion sequence and the complete pending queue. A digest
summarizes the semantic data and never replaces comparing it.

Limits: single-threaded kernel; handlers must not read the wall clock, global random
state, threads or the environment; RNG stream positions are not part of the state
digest; replay holds for the pinned NumPy version only. This is a kernel-local
projection, not a cross-service standard, snapshot or restore format. The tests
(`test_serialization.py`, `test_replay.py`, `test_replay_validation.py`) bound this for
the toy handlers and are not BENCH-SIMVAL-001 or REPRO-NONOWNER-001 evidence.

## Realism validation suite (WP-SIM-009)

`manufacturing_simulator.realism` holds V-MICRO-01..06, RV-01..15, an independent KPI
recalculator over raw events and the RealismReport. No reference or calibration set is
approved, so it runs only as `ABSTRACT_TEST`: RL-3 is not claimed, and RV-14 is
reported as unsupported. The seeds, the bootstrap interval and its pass rule are
exploratory choices, not canonical thresholds: the report assigns no formal result and
keeps RL-3, BENCH-SIMVAL-001 and DEP-049 `NOT_MET`.

    python -m manufacturing_simulator.realism --run-id ID \
      --report report.json --raw events.jsonl.gz

The command refuses to overwrite either file and exits 1 if any case fails. Keep ad hoc
raw event outputs outside Git; only a run explicitly retained as WP evidence belongs under
`evidence/WP-SIM-009/`. A local run is not BENCH-SIMVAL-001 evidence.

## Physical facility view (WP-SIM-003)

`OperationalFacility.physical_view(now)` returns an immutable, identity-ordered copy of
the physical facts the model owns; `now` is the caller's kernel time.

```python
view = facility.physical_view(kernel.status().now)
view.lots[0].route_position  # route, route revision, visit, 0-based position, class
view.equipment[0].operational_state, view.equipment[0].maintenance_activity
```

`maintenance_activity` is `NONE`, `PLANNED` or `CORRECTIVE`: the service running now.
It is not Core's `maintenance_state`, and no mapping to it is defined. Health and wear
are not in the view. There is no simulation run or branch identity, Core aggregate
identity or revision, or per-equipment revision; consumers must not fill them in.
`local_revision` is the Simulator's own and `DispatchGate` rejects any other value.
The view is a local typed value, not a published or event contract.

## Core-bound operational history v3 (WP-SIM-007)

`manufacturing_simulator.history_binding.export_operational_history_v3` only
binds references when the Simulator event and authenticated Core snapshot carry
the same world, run, branch, lot, route visit and equipment identities. It
attaches a serialized component only when the event itself carries that exact
component identity and Core confirms that it belongs to the same lot. It never
fans a lot event out to components or infers product family, operation or
resource identity. Incomplete joins remain `UNBOUND` and are not dataset
eligibility evidence.

The demo-runtime `CoreIdentitySnapshotHttpSource` sends the versioned Core
query with a bearer token from the exact `cap-simulator-history` client
credential provider (CHG-094). `export_history_with_core_snapshots` obtains one
snapshot for each deterministic world/run/branch context before creating the
v3 artifact. A Core query failure aborts export; it does not fall back to a
fixture, direct Core table read or an inferred identity map. The transport
does not certify freshness or dataset eligibility; those remain consumer-side
gates.

The Core-bound v3 export CLI is `cap_demo_runtime.core_history_export_cli`. Run it
from the `demo-simulator-producer` container, which receives only the
`cap-simulator-history` client credentials and `core:simulator-identity:read`
capability. Supply an existing canonical Core order ID; the exporter queries Core
for each exact generated world/run/branch and fails the entire export if any query
fails. It never substitutes contract-test fixtures or invents Core identities.
The output is an immutable `events.jsonl` plus a versioned manifest. Consumers must
still require exact bindings and their own completeness/eligibility checks; an
`UNBOUND` artifact is not eligible for M2 or M3.

Example after the Simulator producer service is running:

```text
docker compose exec demo-simulator-producer python -m cap_demo_runtime.core_history_export_cli \
  --scenario-id synthetic-rework --scenario-version 1.0.0 \
  --seed-set-id operational-development --seed-set-version 1.0.0 \
  --core-order-id "$CORE_ORDER_ID" --branch-id PRIMARY \
  --output-dir /tmp/sim007-core-history-v3
```

The command creates the export inside that container's temporary filesystem. Copy
an artifact to an approved evidence destination only after verifying its manifest,
contract, exact canonical references and dataset eligibility; do not commit generated
datasets to Git.

### M2 tardiness cohort profile

`python -m cap_demo_runtime.m2_cohort_export --profile m2-tardiness-cohort` exports
`core-bound-m2-tardiness-cohort@1.0.0`. The default `component-history` profile is
unchanged.

- Every selected Core order needs at least three canonical lots, each with serialized
  components, on the order's route. Otherwise the export fails and writes nothing.
  The CHG-151 independent-cohort seed has one lot per order, so it cannot use this
  profile; the dedicated opt-in M2 seed below supplies three-lot orders.
- All lots release at tick 0 and share the route's equipment. The first two lot IDs in
  sorted order get the minimum route processing time as deadline; the rest get the
  worst-case time to process every lot serially.
- `LOT_RELEASED` events carry `due_at` (integer simulation tick) and
  `due_at_source=SIMULATOR_SCENARIO_CONFIG`. These are synthetic scenario inputs,
  not Core or factory due dates.
- No label is exported. Tardiness comes from comparing `due_at` with the tick of the
  lot's `LOT_COMPLETED` event. Parsing and evaluating it belongs to the downstream
  M2 consumer (WP-ML-006).

#### Multi-lot Core seed (opt-in)

The dedicated M2 seed (`cap_demo_runtime.history_seed`, WP-ML-006) creates ten
disjoint three-lot orders for this profile. It is off by default and is enabled only by
`CAP_ENABLE_M2_TARDINESS_COHORT_SEED`, which `python -m cap_demo_runtime.seed` (the
`demo-seed` service command) reads. The value must be exactly `0` or `1`; anything
else fails the seed before any insert.

- Each order `SIM-TARDINESS-COHORT-NN-ORDER` (`NN` = 01..10) has its own product
  family, one CNC and a route with two visits on that CNC, shared by its three lots
  `SIM-TARDINESS-COHORT-NN-LOT-01..03`. Every lot has one serialized component,
  `<lot id>-COMP-01`: 10 orders, 30 lots and 30 components. These identities are
  separate from the CHG-151 cohorts, so `CAP_ENABLE_INDEPENDENT_HISTORY_COHORT_SEED`
  is neither needed nor implied.
- The seed only inserts absent rows, in the existing seed transaction, and never
  updates one. Core rows with the same identity but different facts raise
  `HistoryIdentityConflict`. Re-running with `1` is a no-op.
- Rows are not removed when the flag is later set to `0` or unset. The seeded rows
  stay in Core and the three-lot profile keeps working on them; removing them is a
  Core data change outside this producer.
- `infra/compose/compose.yaml` forwards only `CAP_ENABLE_SYNTHETIC_HISTORY_SEED` to
  `demo-seed` and `stack.sh up` rewrites its `demo-seed.env`, so supply the variable
  on the one-shot run itself. Against a stack that is already up and migrated, from
  the repository root (use `-p <name>` if the stack runs under
  `CAP_COMPOSE_PROJECT_NAME`):

  ```bash
  docker compose -f infra/compose/compose.yaml --profile core run --rm --no-deps \
    -e CAP_ENABLE_M2_TARDINESS_COHORT_SEED=1 demo-seed
  ```

  `--no-deps` starts nothing else, and the rows are written to that stack's Core
  database; run it only against a database where persistent synthetic rows are wanted.
  The `core` profile is one of the profiles that define `demo-seed`; `platform`,
  `full`, `e2e` and `ai` work as well.
- The `m2_cohort_export` command-line entry point selects the dedicated
  `DEFAULT_M2_TARDINESS_COHORTS` when `--profile m2-tardiness-cohort` is selected;
  the default `component-history` profile continues to use the CHG-151 cohorts.
  `--cohort-count` selects the first 5..10 disjoint orders from the selected family.
  `ci/integration/test_m2_tardiness_cohort_core.py` checks this producer against a
  disposable PostgreSQL Core: it applies the seed, reads the identity snapshot with
  the real Core query and checks identities, lots, components, shared route and
  equipment, BOUND/SYNTHETIC/non-Oracle export, late and on-time outcomes from actual
  `LOT_COMPLETED` ticks, idempotent re-seeding, disjoint cohorts and identical repeat
  exports. It runs in the `t1-integration` job, which pull-request CI skips and a
  `workflow_dispatch` with `run_integration=true` runs.
- This is synthetic producer support. The identities, due dates and outcomes are
  simulation inputs and outputs, and nothing here is a WP-ML-006 consumer, model
  evaluation or accepted-dataset result.

## Model observation context (WP-SIM-006, CHG-147)

A facility constructed with an `ObservationScope` numbers what it exposes. Without one
it behaves as before and `observe` is refused.

```python
scope = ObservationScope(run_id, PRIMARY_BRANCH)  # both explicit, no default
facility = OperationalFacility(config, provider=fifo(), observation=scope)
...
observation = facility.observe(kernel.status().now, TimeUnit.MICROSECOND)
observation.observation_sequence, observation.equipment[0].local_revision
```

- `observation_sequence` orders observations of one world, run and branch, once per
  applied event that changes what is shown. Reading and hidden health do not advance it.
- A machine's `local_revision` is compared for equality only.
- `planned_window_waiting` is a maintenance window that opened while the machine was busy.
- Observe between events; a call from inside an event is refused.
- Only `PRIMARY` is accepted. The model keeps no run registry, so the launcher must not
  reuse a run id. Neither value authenticates or authorizes anything.
- The Demo Lab (`_simulator_run`, `_quality_simulator`) and `scripts/demo_flow.py`
  (`_run_simulator`) pass the fresh run id and `PRIMARY` they already create, and already
  give to `physical_view`, as the scope. `physical_view` itself is unchanged.
- The observation is a local value, not a registered or event contract. It has no Core
  identity, revision, `maintenance_state` or timestamp.
