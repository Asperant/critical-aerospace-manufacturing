# Scheduler dispatch baselines — WP-SCH-001

Offline Python library (`manufacturing_scheduler`) with the five mandatory dispatch
rules, their `BaselineDefinition` records and a seeded synthetic instance
generator. It selects a job for a caller-built context; it has no server, store,
broker or Core access, performs no production constraint validation and executes
nothing. It is not the optimized scheduler (CP-SAT, rolling horizon) and not the
Priority-Based Dispatch rule named in docs/02, which are other work.

| ID | Rule | Primary key, smallest first |
|---|---|---|
| `SCH-B1` | FIFO | `queue_entry_tick` |
| `SCH-B2` | EDD | `due_tick` |
| `SCH-B3` | CR | `(due_tick - now) / remaining_route_ticks`, an exact `Fraction`; an overdue job keeps its negative ratio |
| `SCH-B4` | SPT | `operation_ticks`, the **next operation** only |
| `SCH-B5` | SRPT | `remaining_route_ticks`, the **whole remaining route** |

- Ties break by `queue_entry_tick`, then `job_id`, so the input order never matters.
- Only jobs that are `ELIGIBLE` and released (`queue_entry_tick <= now`) are ranked.
  Eligibility is a caller-supplied fixture input. `INELIGIBLE` and `COMPLETED` jobs
  never win; an empty result is `NO_CANDIDATES`, a normal outcome.
- SRPT ranks at the supplied decision epoch. Nothing is preempted.
- Time is a local integer count of a declared `tick_unit`; no wall clock is read.
  Jobs and context must declare the same unit.
- The CR formula and the SPT variant are documented implementation choices
  (docs/01 leaves the exact versioned formula to the implementation).

`generate(OfflineInstanceConfig, seed)` draws from its own `PCG64` stream
(`SeedSequence(seed, spawn_key=(1,))`). The result depends on the configuration and
seed alone, never on global state, the hash seed or the clock; replay guarantees hold
for the pinned NumPy version only. Instances are synthetic fixtures: not real
factory data, not a canonical ScenarioDefinition and not research evidence.

`BASELINES` holds the five records (docs/01 Item 14 metadata). Each is
`IMPLEMENTED` and `NOT_FROZEN`; none is VERIFIED, TUNED, FROZEN or EVALUATED. The Git
SHA is bound when a run is captured, never stored in the record. Comparator class
and strength cite the canonical text where it exists; elsewhere they are a proposal
for owner review.

Run from the repository root (`ci/README.md` T0 section):

    uv run --project ci --locked python -m pytest -c services/scheduler-service/pyproject.toml \
      services/scheduler-service/tests -q -p pytest_quarantine
    uv run --project ci --locked pyright --project services/scheduler-service/pyrightconfig.json

The tests use hand-calculated cases and synthetic instances. They are not
BENCH-SCH-001 or BENCH-RQ2-001 evidence.


---

# Scheduler snapshot consumer and RecoveryPlan contract — WP-SCH-002

Offline Python library (`manufacturing_scheduler`) with two jobs: consume the published
`core.scheduling-snapshot.v1` strictly, and decode, validate and serialize the
`scheduler.recovery-plan.v1` proposal (IC-SCH-004, see `contracts/v1/README.md`). It has no
server, store, broker or Core access, no independent validator in this module (see the validator and CP-SAT
sections below), and it activates,
approves and executes nothing. The dynamic generator (DEP-083) and the production validator
(DEP-084) are later work and are neither implemented nor certified here.

## Snapshot consumer (`snapshot.py`)

- `parse_snapshot(payload, expected_world_id=…, policy=FreshnessPolicy(now, mode))` returns an
  immutable `PlanningSnapshot`. Consumed fields: `contract_version`, `world_id`,
  `snapshot_revision`, `generated_at`, `freshness.{status,valid_until}`, each lot's `id`,
  `revision`, `route_position.{route_id,visit_id,position,operation_class_id}`, `priority`,
  `due_at`, `eligible_equipment_ids`, each equipment's `id`, `revision`, `maintenance_state`, and
  `current_schedule_version`. Opaque ids and revisions are kept exactly (no trimming, case
  folding or coercion; no implicit primary world).
- Rejected with a stable value-free `SnapshotError.code`: wrong version or world, missing,
  unknown or Oracle-named fields, whitespace in ids, non-integers (bool, `1.0`), naive or
  non-UTC or malformed timestamps, duplicate lot, equipment or eligibility ids, eligibility
  naming absent equipment, an inconsistent freshness window, duplicate JSON fields, `NaN` and
  `Infinity`. Stricter than the Twin's own check where the published schema is.
- **Clock and freshness.** The caller supplies an aware UTC `now`; the package reads no clock and
  invents no maximum age. A snapshot is *expired* when `now >= valid_until` (the end is
  exclusive) and *from the future* when `generated_at > now` (a future snapshot is always
  rejected). `FreshnessMode.NORMAL` accepts only a `FRESH`, unexpired snapshot. In `DIAGNOSTIC`
  mode a degraded, stale or expired snapshot is returned as `DIAGNOSTIC_ONLY` with its reasons;
  it is never promoted to `FRESH`, and `propose_recovery_plan` refuses it. No UTC-to-simulation
  time conversion is attempted.
- **Public boundary only.** `read_planning_input` makes one read through a `SnapshotReader`;
  `TwinSnapshotReader` binds an already-authenticated context to `TwinQueryAPI`
  (`get_scheduling_snapshot_v1`). No private store, no per-entity calls, no retries, no new
  identity system; a denied read raises the Twin's own error.
- **Known incompleteness.** The v1 snapshot has no processing durations, remaining route, holds,
  queues, maintenance windows or simulation time. `PlanningInput.gaps` lists them
  (`InputGap`), `complete` is `False`, and `require_full_instance()` raises
  `IncompleteInputError`. `maintenance_state` `AVAILABLE` and lot eligibility are producer
  labels, not feasibility; the absence of a hold field is not the absence of a hold.

## Plans (`plans.py`)

`RecoveryPlan.from_wire` / `from_json` decode strictly into frozen dataclasses and `to_wire`
serializes them back (stable round trip). `check_snapshot_binding` ties a plan to the snapshot it
cites. `propose_recovery_plan(planning_input, header, candidates, now=…)` is the typed producer port: it
takes candidates from the caller, computes nothing, refuses a candidate that already carries a
validity report, and emits `validation_result: NOT_RUN` only. Construction is a *current* act, so it
rechecks freshness at the caller-supplied aware-UTC `now` (never a hidden clock, and a retained
`NORMAL` label proves nothing): the snapshot must be `FRESH`, already generated and unexpired
(`now < valid_until`), and the plan may not be generated at or after the source's expiry. Decoding a
historical plan with `from_wire` is a separate act and needs no clock.

## Verification

    uv run --project ci --locked python -m pytest -c services/scheduler-service/pyproject.toml \
      services/scheduler-service/tests -q -p pytest_quarantine
    uv run --project ci --locked pyright --project services/scheduler-service/pyrightconfig.json

The tests use the published snapshot fixture, the real `TwinQueryAPI` over a fixture provider
(`FIXTURE_ALLOWED`; not a live authenticated service) and hand-written development plans. They
are not TEST-UI-PLAN, AV-SCEN-01/02, E2E-01, BENCH-E2E-001 or BENCH-SCH-001 evidence.

## Independent schedule validator — WP-VALID-001 (FR-SCH-005)

`schedule_validator.validate(plan, snapshot, now=utc)` is a separate package in this
project with its own wire readers. It imports only the standard library, never
`manufacturing_scheduler`, Core or Automation (a test enforces this both ways), never
reads the producer's `validation_result`, and never raises on data: a malformed or
unknown input or a bad clock is an `INVALID` report with a stable code and a JSON path.

It checks what the published `core.scheduling-snapshot.v1` and `scheduler.recovery-plan.v1`
carry: world, snapshot revision, time and schedule-version binding; snapshot and plan
freshness; lot and equipment revisions; the lot's current route step; equipment
eligibility and maintenance state; interval, horizon, duplicate and overlap rules for every
candidate; and that the planner is not the validator. `VALID` is returned only if every
canonical constraint is checked and satisfied. Today active holds, capacity, capability,
batch rules, rework validity, later route steps, maintenance windows and the plan digest
algorithm are not published, so the best result is `INCOMPLETE` and the report lists what is
`unverified`. It judges only: nothing is activated, approved or executed.

## CP-SAT hard-constraint model — WP-SCH-003 (FR-SCH-004, FR-SCH-009)

`manufacturing_scheduler.cpsat.solve(problem, profile)` encodes a stated `SchedulingProblem`
(`cpsat_problem`) in OR-Tools CP-SAT. Hard: machine eligibility, machine capacity, route precedence
(re-entrant routes allowed), fixed maintenance/outage windows, release ticks and the horizon. Held lots are
left out and reported (SCH-INV-05). Due ticks are not hard (SCH-INV-03); they enter only the objective, total
tardiness in ticks, which is a development objective and not a canonical `ObjectiveProfile`. Statuses are the
canonical ones: `OPTIMAL` only when CP-SAT proved it (SCH-INV-08), `TIME_LIMIT_WITH_SOLUTION`, `INFEASIBLE`
with one of the canonical reason codes (never bare), and `FAILED` with a diagnostic. A `SolverProfile`
(mode, time budget, workers, seed) is explicit and never defaulted; one worker and a fixed seed make a run
repeatable. The module is imported on demand, not from the package init, and it neither imports nor feeds the
independent validator: the model's own feasibility is not a validation.

**What it does not do.** Every number is an explicit input, because the published snapshot carries no
processing times, capacity, maintenance windows, holds or later route steps; no snapshot adapter exists and
nothing is invented to obtain a solution. It does not produce a `RecoveryPlan` candidate (the contract's solve
status vocabulary differs from the canonical one), choose an operational budget, or measure anything: the
tests use synthetic problems and are not BENCH-SCH-001 or BENCH-PERF-SCH. OR-Tools is a pinned dependency of the
locked CI toolchain (`ortools==9.15.6755`).

## Rolling-horizon and event-triggered rescheduling — WP-SCH-004 (FR-SCH-002, FR-SCH-003)

`replanning.replan(observation, baseline, triggers, policy, seconds_per_tick=...)` answers `NO_ACTION`,
`LOCAL_REPAIR`, `FULL_RESCHEDULE` or `HEURISTIC_FALLBACK` and returns a candidate with the reasons, the
released and running commitments and the change against the baseline. `run_rolling_horizon` repeats it; only
a candidate the caller's activation owner adopts becomes the next baseline.

- **Progress is stated, never inferred.** `Observation.progress` has exactly one fact for each
  job's next operation: `NOT_STARTED`, `RUNNING` (machine and actual start) or `INTERRUPTED`.
  Running work is never moved; a planned start in the past that is `NOT_STARTED` is scheduled
  again. Occupancy beyond capacity or horizon is refused.
- **Interrupted work is blocked, not restarted.** Paused, or resumed after a pause, its remaining
  duration is unknown. Its job is in `blocked_job_ids`, its machine slot is not planned, jobs that
  could only use such a slot are blocked too, and `scope_complete` is false. With nothing else to
  plan there is no candidate.
- **The stated problem decides feasibility.** A commitment that no longer holds (machine,
  eligibility, duration, window, capacity, precedence, hold) is released whether or not an event
  arrived. A current failure or hold event that the problem does not reflect is refused.
- **Repair, then fall back.** Local repair keeps feasible commitments fixed. If that has no
  solution it solves once more with only running work fixed. A result without a candidate is not
  feasible and cannot become a baseline.
- **One decision budget (WP-SCH-005).** The policy's solver limit, capped at 30 s for an
  `OPERATIONAL` profile, covers both solves; each searches only until 90% of it has passed. When
  CP-SAT returns no solution (not when it proves infeasibility), `fallback.heuristic_schedule`
  places lots FIFO at their earliest feasible slot, keeping running work only, or reports why it
  cannot. Either answer has action `HEURISTIC_FALLBACK` (in-process only, no contract change) and
  `fallback` set; a candidate is in `placements`, and is not validated or execution-eligible.
  Model building, solver shutdown and the heuristic are not preemptible.
- **Stability shapes the choice.** Moving a commitment costs `shift_weight` per tick and
  `machine_change_weight` per machine, more inside the freeze window (soft, never a hard rule);
  both weights must be at least 1. Hard constraints are never traded.
- **Stability is measured by the AnalysisPackage, not here (WP-SCH-007, FR-SCH-011).**
  `ReplanResult.stability` is `cap_analysis_package.ScheduleStabilityV1` from
  `compare_schedule_plans_v1` (versioned metric definitions; machine-only assignment changes, changed
  machine membership, sequence-pair disruption, median start shift in seconds, changed-assignment
  percentage over the union of operations). It is computed after the solve from the placements alone and
  never enters the objective, the weights or the solver. The adapter (`schedule_plan`,
  `schedule_stability`) maps `(job_id, operation_id)` to one JSON-encoded package operation id, ranks
  each machine's placements by `(start, end, job, operation)` for the sequence, and labels each plan with
  a local digest of world, revision, scale and placements (`sch-local-plan-…`; a comparison identity, not
  a RecoveryPlan or release identity). A baseline with no placements, or a candidate with none, has no
  package comparison and `stability` is `None`. The Scheduler's former local `Stability` record
  (`compared_operations`, per-mille shares, summed tick shifts) no longer exists; no serialized contract used it.
- **The tick length is the caller's.** The comparison is in seconds, so a call with a baseline needs an
  explicit positive integer `seconds_per_tick` (validated before any solve); `run_rolling_horizon`
  requires it. Nothing is inferred from `tick_unit` and there is no default. Without a baseline nothing is
  compared and it may be omitted, as the measurement harness does. The scheduling HTTP API's
  `tick_seconds` belongs to plan requests; no API path calls `replan` yet, so none supplies this value.
- **Cadence** runs from the last solve. A policy must accept the safety triggers.
- **Policy** is explicit, without defaults, and reported as `DEVELOPMENT_UNFROZEN`.

Not provided, and not claimed:

- No event subscription. `snapshot_triggers` compares two published snapshot reads (maintenance
  state, priority, eligibility); a maintenance label is never read as failure or recovery. Those,
  holds, schedule invalidation and quality excursions are typed inputs from the caller;
  `UNBOUND_SOURCES` says which producer contract is missing.
- No resume or remaining-work fact exists, so interrupted work cannot be recovered here.
- Durations, capacity, windows, holds, progress and the baseline plan are caller inputs; no
  published contract supplies them to the Scheduler. Priority has no weight in the objective (the problem has no priority).
- No activation, execution eligibility, independent validation or RecoveryPlan output.
- Component tests only: not AV-SCEN-02, BENCH-SCH-001, BENCH-RQ2-001 or DEP-079/080/081/086/088. The
  stability tests (`tests/test_stability.py`) check the adapter on synthetic placements; the formal
  BENCH-SCH-001 (8 families × 30 paired seeds) and BENCH-RQ2-001 (4 families × 20 paired seeds with
  realized execution outcomes) runs have not been made.

## Measurement harness — WP-SCH-005 (NFR-CAP-006, NFR-CAP-007)

`measurement.measure(instances, policy, scale=..., repeats=..., environment=...)` is opt-in. It runs
each caller-stated `Instance` as an initial scheduling decision and returns a JSON-ready record of
inputs, commit and package source digest, versions, wall time, outcome, candidate and
fallback/no-plan counts. It rejects more
than the `SP-NORMAL` (100 eligible lots, 50 relevant tools) or `SP-STRESS` (250, 100) ceilings;
the problem type also stops at 1,000 operations. The record is `RAW_UNACCEPTED`: the stress mix,
measurement profile and hardware acceptance are open, it does not run the ScheduleValidator, and
it is not BENCH-PERF-SCH evidence.

## Synthetic workload measurement CLI — WP-PERF-006

From the repository root:

    PYTHONPATH=services/scheduler-service/src uv run --project ci --locked \
      python -m scheduler_evaluation.workload_cli input.json output.json

The input is one JSON object with exactly these fields; each is required, unknown or repeated
fields are rejected and nothing is defaulted:

- `schema_version`: `scheduler.workload-run-input.v1`
- `workloads`: a non-empty list of `{"seed", "config"}`, `config` holding every `WorkloadConfig`
  field (`workload.py`)
- `policy`: every `ReplanPolicy` field, with every `SolverProfile` field under `solver`
- `scale`, `repeats`, `environment`: as for `measurement.measure`; each config's `scale` must match

The output file must not exist and its directory must. Exit 0 means the record was written, even
if runs have no plan (`EXPLICIT_FAILURE`); exit 2 means no record was written.

The record keeps the `measurement` record above unchanged and adds the workload identities (seed,
config and problem digests), `accounting` and `input_file_sha256`. `accounting` keeps solver
candidate, fallback candidate, explicit failure and nothing-to-plan apart. Its
`partial_validation` runs the `schedule_validator` on the first operation of each lot only, so its
best verdict is `INCOMPLETE` and no candidate is called feasible.
`measurement.source.package_sha256` covers `manufacturing_scheduler` only.

The record is `RAW_UNACCEPTED` and synthetic: it names no measurement profile or sampling method,
binds no release, environment, hardware or workload manifest, and is not BENCH-PERF-SCH,
NFR-PERF-008 or NFR-CAP-006/007 evidence.

## Operating the HTTP runtime: health and telemetry

`python -m manufacturing_scheduler serve` runs the HTTP API. `CAP_SCHEDULER_DSN` is required;
`CAP_SCHEDULER_HOST` defaults to `0.0.0.0` and `CAP_SCHEDULER_PORT` to `8085`.

- `GET /healthz` is liveness only. It returns a fixed `status`, `service` and `contract` body and
  checks no dependency.
- `GET /health/ready` returns a `cap.health/v1` report. It exists only when `create_scheduler_app`
  receives both `telemetry` and a `database_probe`, as `create_app_from_env` does.
  - Two required checks: `ortools-solver` (the CP-SAT import) and `postgres-scheduler` (a read-only
    query of `scheduler.candidate_recovery_plan` that returns no row). If either is unavailable the
    status is `UNAVAILABLE` with HTTP 503, otherwise `READY` with 200. Write access and the Twin are
    not checked.
  - The `X-Correlation-Id` request header is used, or an ID is allocated when it is absent or
    invalid; the response header and report carry it. Other routes do not propagate it.
  - A failed store check logs `scheduler.readiness_failed` with `SCHEDULER_STORE_UNAVAILABLE` and no
    exception text. Check the DSN, PostgreSQL, the migration
    (`python -m manufacturing_scheduler migrate`) and the runtime role's read grant.
- **Telemetry:** `create_app_from_env` writes `cap.log/v1` JSON to stdout, also exports over OTLP when
  `OTEL_EXPORTER_OTLP_ENDPOINT` is set, and shuts telemetry down when the app stops.
  `CAP_ENVIRONMENT_CLASS` defaults to `LOCAL`; other classes require `CAP_ENVIRONMENT`, and
  `EVALUATION` and `DEMO` also require `CAP_RELEASE_ID`. Invalid values stop startup.

No live or deployed readiness is claimed: Compose does not run `scheduler-service`, and
`infra/observability/health_targets.json` lists it with probe `none`.
