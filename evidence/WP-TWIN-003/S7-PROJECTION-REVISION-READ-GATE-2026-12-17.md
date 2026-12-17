# Twin projector revision read gate

Date: 2026-12-17  
Branch: `integration/s7-facility-state-complete`  
Commit: `65367e0`

`FacilitySnapshotStore.read_current` now requires the durable Twin
`projection_revision` row to be present and `FRESH` before returning a
facility snapshot. This keeps stale, degraded, or uninitialized event
projections fail-closed even when the separately stored facility snapshot row
still says `FRESH`.

Focused verification:

- `services/operational-twin/tests/test_facility_snapshot.py`: 14 passed.
- The added parameterized test covers `STALE`, `DEGRADED`, and missing
  projector revision state.
- Twin Pyright: 0 errors, 0 warnings, 0 informations.

The live browser stale-state acceptance was not rerun after this change. The
isolated Compose stack was not healthy during this attempt, so this evidence
does not claim browser acceptance or end-to-end completion.
