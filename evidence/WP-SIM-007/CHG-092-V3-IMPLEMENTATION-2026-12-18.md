# SIM-007 additive Core identity binding v3

Date: 2026-12-18
Branch: `wp/WP-SIM-007-history-v3`
Control: CHG-092
Requirements: FR-SIM-007, FR-ML-007, FR-ML-008, FR-EVAL-002

## Implemented

- Added the additive `simulator.operational-history-export.v3` schema and contract registry entry. v1 and v2 remain unchanged.
- Added a deterministic v3 history adapter that binds only Core snapshots with the exact generated world, run and branch context, and only exact matching Core lot, route visit and equipment identities/revisions.
- Multiple Core order snapshots may contribute to one run. Per-event Core content digests are retained and run-level digest sets are explicit.
- Simulator scenario/run revision and Core entity revisions remain independent. The Core content digest is recorded as content provenance only; it is not treated as a DB revision, freshness assertion, signature or correspondence proof.
- Lot-level Simulator events do not receive a serialized-component identity. Vision observations remain a separate producer contract. Oracle inputs remain excluded.

## Executed checks

- `services/manufacturing-simulator/tests`: 582 passed.
- Simulator Pyright: 0 errors.
- Ruff lint and format checks passed for the changed Simulator module and tests.
- The focused v3 binding test uses test-only synthetic Core snapshots and verifies exact ID/revision copy, digest validation, and explicit component unbinding. It is a contract/unit test, not live infrastructure acceptance or an M2/M3 training dataset.

## Remaining integration condition

The Core query currently has a transport-free repository adapter and contract, but no authenticated HTTP client/server operation for Simulator. No Simulator service principal or exact read scope for `core.simulator-identity-snapshot.v1` is present. The adapter therefore has no authorized runtime query source yet; no live Core-bound export, M2/M3 dataset, or model run is claimed. The existing `core:facility-state:read` grant is not silently reused for this distinct query. Implementing the authenticated Core query requires the exact least-privilege service identity/scope binding to be recorded through the applicable authority decision.
