# WP-TWIN-003 current-main verification — 2026-12-10

Source main: `42a900382c23a63a9502ea2e2b70ebb24cc23b7b`.

## Canonical context

- Owner: Asrın Dündar.
- Requirements: FR-TWIN-008, NFR-PERF-001, NFR-PERF-004.
- Selected DoD: DOD-WP-01, 02, 03, 04, 06, 07, 12.
- `projectctl startability WP-TWIN-003`: `STARTABLE`; no HARD + START blocker.
- `projectctl check-done WP-TWIN-003` before this record: `UNKNOWN`, because
  the required post-merge evidence record was absent.

## Focused verification

Using the repository-locked CI environment on the exact source-main checkout:

- `uv run --project ci --locked python -m pytest -c services/operational-twin/pyproject.toml services/operational-twin/tests/test_scheduling_snapshot.py services/scheduler-service/tests/test_snapshot_twin.py services/manufacturing-core/tests/test_scheduling_snapshot_contract.py -q` — **28 passed**.
- `uv run --project ci --locked python -m pytest -c services/scheduler-service/pyproject.toml services/scheduler-service/tests/test_snapshot.py -q` — **66 passed**.

The exact-main GitHub workflows at `42a9003` succeeded: CI `48424348447`,
projectctl full regression `48424348568`, and release `48424348502`.

## Acceptance boundary

These tests cover the versioned SchedulingSnapshot fixture and adapter,
world/freshness validation, read-scope denial, bounded query-duration metrics,
and the Scheduler adapter. They do not prove that a production query provider
reads the persisted Twin projection. The current contracts do not specify the
projection mapping for route position, priority, due time, eligible equipment,
schedule version, and freshness, or a production query transport. No provider,
route, wire protocol, or missing event contract is inferred here.

This run is not a measurement of NFR-PERF-001 backend/BFF latency or
NFR-PERF-004 event-to-readable-projection latency, and it is not AV-SCEN-01
integrated acceptance. Those remain `NOT_YET_EXECUTED`. This record does not
certify DOD-WP-01 or WP completion; no DONE or lifecycle claim is made.
