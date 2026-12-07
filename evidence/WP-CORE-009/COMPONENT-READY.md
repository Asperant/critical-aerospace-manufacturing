# WP-CORE-009 — COMPONENT_READY

Status: `COMPONENT_READY`

This artifact is attributable to Asrın Dündar / `Asperant` and binds
`DN-CORE-LIFECYCLE` and `DEP-020` to the merged WP-CORE-009 implementation.
It is not a WP-CORE-009 `DONE` claim and does not certify DEP-019 integration
readiness.

## Exact binding

- Producer: `WP-CORE-009`
- Readiness node: `DN-CORE-LIFECYCLE`
- Readiness level: `COMPONENT_READY`
- Consumer edge: `DEP-020`
- Consumer: `WP-CORE-002` / `DN-CORE-TRANSITIONS`
- Implementation PR: #146
- Implementation merge SHA: `84bebc4d925e0c0c093edeb980195d0b37de4721`
- Validated current-main SHA: `2f9e1a3055f72ba17e560db72ef67f121b0d4320`
- Evidence refresh PR: this evidence-only change set; its PR identity is recorded in the merged GitHub change (no product code changes)
- Evidence change control: `CHG-059`

## Implemented component

The component provides immutable `ProductionOrderState`, `LotState`, and
`SerializedComponentState` records using the current CORE-001 identity and
revision contract. Order, lot, and serialized-component lifecycle values are
canonical and validated. Lot/component execution state is a separate dimension
with the re-entrant-safe `READY`, `QUEUED`, `RESERVED`, `DISPATCHED`,
`PROCESSING`, and `STEP_COMPLETED` values.

Persistence is provided by forward-only migration `0003_lifecycle` and the
repository state mapping. The v1 CORE-001 order-query contract shape is
unchanged. No transition operation, transition legality, hold/release, rework,
split/merge, or CORE-002 transition-engine behavior is implemented here.

The previous 2026-11-25 post-merge snapshot is preserved unchanged at `evidence/archive/WP-CORE-009/POST-MERGE-2026-11-25.json`; this folder contains the single active current post-merge record.

## Current-main validation — 2026-12-07

The current-main refresh is bound to `2f9e1a3055f72ba17e560db72ef67f121b0d4320`. Focused results:

- `tests/test_lifecycle.py`: 9 passed.
- Disposable PostgreSQL 18 `tests/persistence/test_persistence.py -m integration`: 28 passed; lifecycle state rows round-tripped through `CoreRepository` with the migration/runtime roles.
- DEP-020 consumer check using existing WP-CORE-002 transition unit and PostgreSQL persistence tests: 44 passed. This confirms current consumer use of `LotState`; no WP-CORE-002 implementation scope is claimed by this producer artifact.
- Trace validation: PASS with no findings; strict trace drift: no drift.
- Exact-main CI: `ci` 47731708023, `projectctl-full-regression` 47731707980, and `release` 47731708039 all succeeded on `2f9e1a3055f72ba17e560db72ef67f121b0d4320`.

Disposable test containers and test-created PostgreSQL databases/roles were
removed after execution. The current `FR-CORE-003` trace evidence remains
`EVIDENCE_PENDING` for the broader legal-transition and end-to-end acceptance;
this component record does not advance that requirement state.

## Historical implementation evidence

The original implementation PR recorded 270 Core non-integration tests,
static checks, and the lifecycle migration/persistence CI work at its then-current
revision. The current-main results above supersede the old source binding for
present acceptance and retain that history without rewriting it.

## Remaining boundary

`DEP-019` remains `HARD / INTEGRATION / SKELETON_READY`; its canonical
`DN-RT-PG` readiness is `NOT_READY`. This later-stage runtime gate does not
invalidate local component readiness. WP-CORE-009 remains separate from
WP-CORE-002 transition legality and is not marked `DONE` by this artifact.
