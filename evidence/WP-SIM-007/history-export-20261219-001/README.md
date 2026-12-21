# Authenticated Core bound history export 2026-12-19

This immutable export was produced by the isolated `cap-s7-history-export-20261219`
Compose project through the authenticated `cap-simulator-history` read-only Core
identity snapshot query (`core.simulator-identity-snapshot.v1`, CHG-094). It did
not use the shared acceptance stack, fixtures, or Oracle data.

## Artifact identity

- Export contract: `simulator.operational-history-export.v3`
- Scenario: `core-bound-history@1.0.0`
- Seed set: `operational-development@1.0.0` (`7, 19, 43, 101`)
- Simulator: `opsem-1`
- World and branch: `DEMO-WORLD` / `PRIMARY`
- Config digest: `sha256:6600a3b840b147df72101a06ba1545c8300a5d212041382086a8844d4c54aa8d`
- Events: 24 (six per seed), each bound to an exact run ID and temporal provenance.

## Content hashes

| File | SHA-256 |
|---|---|
| `events.jsonl` | `e0a5c2ec8a3aa1374fc55f96e0cfaa16470b9ed3900f98074ad7738f8bdd3920` |
| `manifest.json` | `e068a31b1c138aa1054af05117ce118dc95d6283b9dea5b6610e868588612466` |
| `eligibility-assessment.json` | `877711055d6feea130a861f454538d2646ea7fd504ca5032e0d756f62cccea70` |

## Consumer eligibility

- M2: eligible for Agent 2's lot-level dataset preparation. The export contains
  exact Core family, lot, route, operation and equipment references. Dataset
  windows, labels, partitioning, target coverage and `DatasetVersion` remain
  downstream work; this artifact is not itself a dataset or performance result.
- M3: ineligible. There are no component-specific operation records or Vision
  `InspectionObservation` joins. No component identity or label was inferred.
- `core_binding_status` remains `UNBOUND` because the export is not component
  bound. This status does not erase the verified lot-level references above.

The eligibility details and consistency checks are in
`eligibility-assessment.json`; the event history and per-run provenance are in
`events.jsonl` and `manifest.json`.
