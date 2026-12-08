# WP-TWIN-003 current-main verification — 2026-12-08

Source main: `ca88cc1a66d66cc2ebbaa1cc2877966cfa78b10c`.

## Focused verification

Using the locked CI environment on the exact-main checkout:

- `uv run --project ci --locked pytest -c services/operational-twin/pyproject.toml services/operational-twin/tests/test_scheduling_snapshot.py services/scheduler-service/tests/test_snapshot_twin.py services/manufacturing-core/tests/test_scheduling_snapshot_contract.py -q`: **28 passed in 0.26s**.
- `uv run --project ci --locked pytest -c services/scheduler-service/pyproject.toml services/scheduler-service/tests/test_snapshot.py -q`: **66 passed in 0.20s**.

An initial collection attempt using `ci/pyproject.toml` failed before test execution because that configuration does not add the operational-twin source directory to Python's import path. Re-running with the service test configuration above collected and passed all tests; the initial collection error is not counted as a test assertion failure.

## Evidence boundary

These `FIXTURE_ALLOWED` tests cover the versioned SchedulingSnapshot fixture,
world/freshness validation, read-scope denial, bounded query-duration metrics,
and the Scheduler adapter. They do not show that a production provider reads the
persisted Twin projection. The current contracts still do not define a complete
projection mapping for route position, priority, due time, eligible equipment,
schedule version, and freshness, and no production query transport is specified.
No provider, route, wire protocol, or missing event contract is inferred here.

This run is not a measurement of NFR-PERF-001 backend/BFF latency or
NFR-PERF-004 event-to-readable-projection latency, and it is not AV-SCEN-01
integrated acceptance. Those remain `NOT_YET_EXECUTED`.

At this revision, the exact-main CI, release, and projectctl full-regression
workflows completed successfully after PR #392 merged: CI `48115063275`, release
`48115063163`, projectctl full-regression `48115063466`. These repository-wide
checks do not change the fixture-only boundary above.

`projectctl check-done WP-TWIN-003` remains `UNKNOWN`: this focused run does not
provide the required post-merge EvidenceBundle, accountable owner certification,
or technical-closure binding. No DONE or lifecycle claim is made.
