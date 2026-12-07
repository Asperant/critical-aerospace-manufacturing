# WP-CORE-009 — COMPONENT_READY

Status: `COMPONENT_READY`.

This attributable Asrın Dündar / `Asperant` artifact binds `DN-CORE-LIFECYCLE` and `DEP-020` to the merged WP-CORE-009 implementation. It is not a WP-CORE-009 `DONE` claim and does not certify DEP-019 integration readiness.

## Exact binding

- Producer: `WP-CORE-009`
- Readiness node / level: `DN-CORE-LIFECYCLE` / `COMPONENT_READY`
- Consumer edge: `DEP-020`
- Consumer: `WP-CORE-002` / `DN-CORE-TRANSITIONS`
- Implementation PR / merge SHA: #146 / `84bebc4d925e0c0c093edeb980195d0b37de4721`
- Validated current-main SHA: `60a8851d43560fc9061ac5fdeaee1a2f044f80eb`
- Current-main run: `RUN-CORE-009-CURRENT-MAIN-60A8851` (`evidence/WP-CORE-009/RUN-CORE-009-CURRENT-MAIN-60A8851.json`)
- Evidence bundle: `EVID-WP-CORE-009-CURRENT-MAIN-60A8851`
- Evidence change control: `CHG-059`

## Implemented component

The component provides immutable `ProductionOrderState`, `LotState`, and `SerializedComponentState` records using the current CORE-001 identity and revision contract. Lifecycle values are canonical and validated. Lot/component execution state remains independent from lifecycle. Forward-only migration `0003_lifecycle` and repository state mapping persist these records. No transition operation or legality, hold/release, rework, split/merge, or WP-CORE-002 behavior is implemented here.

## Current-main validation

At `60a8851d43560fc9061ac5fdeaee1a2f044f80eb`, lifecycle component tests passed 9 cases, real disposable PostgreSQL 18.6 lifecycle persistence passed 28, and the existing DEP-020 consumer unit/PostgreSQL suites passed 44. Exact-main `ci` (47769923538), `projectctl-full-regression` (47769923508) and `release` (47769923322) all succeeded. Detailed commands and boundaries are in `evidence/WP-CORE-009/CURRENT-MAIN-VALIDATION-60A8851.md`.

## Remaining boundary

DEP-019 remains a HARD/INTEGRATION runtime gate with `DN-RT-PG` NOT_READY. The broader FR-CORE-003 trace state remains EVIDENCE_PENDING for transition and integrated scenario acceptance. This component artifact does not mark WP-CORE-009 DONE.
