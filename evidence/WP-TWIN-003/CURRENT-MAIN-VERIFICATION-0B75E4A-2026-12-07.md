# WP-TWIN-003 current-main verification — 2026-12-07

Source main: `0b75e4af35770b0f4b805e76bf5b1ce69545d689`.

## Focused verification

Using the locked CI environment (`uv run --project ci --locked`) on the exact-main source:

- `services/operational-twin/tests/test_scheduling_snapshot.py`, `services/scheduler-service/tests/test_snapshot_twin.py`, and `services/manufacturing-core/tests/test_scheduling_snapshot_contract.py`: **28 passed**.
- `services/scheduler-service/tests/test_snapshot.py`: **66 passed**.
- Main workflows succeeded on `0b75e4a`: CI `47894921873`, projectctl-full-regression `47894922158`, and release `47894922082`.

The test boundary is `FIXTURE_ALLOWED`: fixtures exercise the versioned payload contract, world and freshness validation, denial and malformed-input handling, bounded query metrics, and the Scheduler adapter/consumer. These tests do not establish that a production provider is connected to persisted Twin state.

## Current implementation boundary

`TwinQueryAPI.get_scheduling_snapshot_v1` validates a caller-supplied snapshot provider and the Scheduler adapter consumes that API. The repository does not wire a provider that reads the persisted Twin projection. The registered snapshot contract defines its output fields, but current event contracts do not specify a complete mapping for route position, priority, due time, eligible equipment, current schedule version, and snapshot freshness. No production query transport is specified here, so this verification adds no route or wire protocol.

NFR-PERF-001's backend/BFF p95 target and NFR-PERF-004's event-to-readable-projection p95/p99 targets have not been measured. This report makes no performance or integrated-scenario claim. Their trace dispositions remain `NOT_YET_EXECUTED`.

`projectctl check-done WP-TWIN-003` remains `UNKNOWN` because no WP-scoped post-merge evidence record exists and the production projection provider/integration boundary remains unverified. No DONE or lifecycle claim is made.
