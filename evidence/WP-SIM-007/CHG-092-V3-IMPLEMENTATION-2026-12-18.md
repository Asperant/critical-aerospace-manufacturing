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
- Added `cap_demo_runtime.core_history_export_cli`, which runs inside the Simulator producer's identity boundary, queries Core with the exact CHG-094 read-only credential for every deterministic run context, and writes the v3 manifest and JSONL event file without overwriting prior artifacts.
- Added CLI writer tests for versioned manifest shape, raw event separation and exclusive creation. These are unit tests, not live producer-consumer acceptance.

## Executed checks

- `services/manufacturing-simulator/tests`: 582 passed.
- Simulator Pyright: 0 errors.
- Ruff lint and format checks passed for the changed Simulator module and tests.
- Core history export and CLI writer focused tests: 4 passed.
- The focused v3 binding test uses test-only synthetic Core snapshots and verifies exact ID/revision copy, digest validation, and explicit component unbinding. It is a contract/unit test, not live infrastructure acceptance or an M2/M3 training dataset.

## Remaining integration condition

The authenticated client and server path are now implemented behind PR #490 and exact CHG-094 grants from merged #488. The live producer-to-consumer query and real v3 export have not yet been run against a current integration stack. No live Core-bound export, M2/M3 dataset eligibility, or model run is claimed. The v3 contract deliberately leaves unmatched references `UNBOUND`; M2/M3 remain ineligible where canonical product-family, serialized-component or operation/inspection-history references are missing. Oracle inputs remain excluded.
