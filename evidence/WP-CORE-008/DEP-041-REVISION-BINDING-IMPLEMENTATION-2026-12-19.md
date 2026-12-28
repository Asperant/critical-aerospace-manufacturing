# DEP-041 independent revision binding implementation

Date: 2026-12-19
WP: WP-CORE-008
Baseline: `9c80d11`

## Implementation

`DispatchGate` now accepts a Core dispatch authorization only when the caller
provides the exact persisted Simulator physical-state snapshot and its explicit
world, run, branch, current time, and configured maximum age. The binding
adapter verifies the snapshot context and freshness, finds exactly one matching
canonical Core lot reference and Simulator physical lot, and requires the Core
revision in that snapshot to equal the committed Core event revision. It records
the Core revision and Simulator-local revision separately. The intake is checked
against the Simulator-local revision; the revisions are never compared to one
another.

The intended runtime input is the verified result of
`read_latest_physical_state_v1` under the Simulator snapshot-store runtime role.
That reader verifies the immutable payload digest and exact world/run/branch.
The physical-state producer captures the canonical Core bindings and local
Simulator state in one repeatable-read transaction. Callers must not pass a
hand-built snapshot to a production gate.

## Evidence boundary

The Simulator unit suite verifies different Core and Simulator revisions on the
positive bound path and rejects stale, mismatched, wrong-run, and wrong-branch
bindings. These unit tests are not real infrastructure acceptance. The current
open PR #383 still calls `DispatchGate.authorize(payload)` directly and records
the existing `LOT_REVISION_MISMATCH`; it must be refreshed to load the exact
persisted snapshot and pass it to the new binding API before the real DEP-041
path can be accepted. Its branch was not modified by this change.

No positive real Core-to-Simulator dispatch, DEP-041 readiness, or WP completion
is claimed by this implementation record.
