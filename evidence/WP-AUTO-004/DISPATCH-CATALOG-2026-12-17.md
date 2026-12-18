# WP-AUTO-004 DispatchLot catalog binding

Date: 2026-12-17
Change: CHG-086 / PR stacked on WP-SEC-003 PR #346

## Implemented

The exact Core `DispatchLot@v1` command is now present in Automation's closed
catalog, backed by the CHG-086 policy classification. The policy's
`UNCLASSIFIED` default is denied. Only
`ROUTINE_ACTIVE_VALIDATED_SCHEDULE` may return L2 `AUTO_ALLOWED`, and the seven
Level 2 gates are covered by negative tests. This catalog entry does not grant
Core's `core.lot.dispatch` permission or create canonical source facts.

## Verification

- Automation suite: 271 passed.
- Ruff lint and format: passed on changed Python files.
- Pyright: 0 errors, warnings, or informations.
- `projectctl validate`: passed (documentation validation only).
- `projectctl startability WP-AUTO-004`: STARTABLE.
- `cap_trace validate --base origin/main`: passed.
- `cap_trace drift --strict`: no drift.
- `git diff --check`: passed.

## Remaining

The authenticated Core actor/service-to-permission adapter and canonical Core,
Simulator, Scheduler, and policy fact bindings are not implemented here. Until
those sources are available and bound, no runtime context is supplied and
DispatchLot remains denied. This is not AV-SCEN-04 acceptance or WP-AUTO-004
completion evidence.
