# S7 training integration boundary

Date: 2026-12-18  
Branch: `integration/s7-facility-state-complete`  
Canonical context: `WP-ML-001`, `WP-SIM-007`; both returned `STARTABLE`  
Governance: `CHG-088` (DEP-048 producer predicate)

## Verified implementation

- The M1, M2 and M3 dataset/model contracts already enforce typed feature and
  label provenance, point-in-time cutoffs, split-manifest membership and sealed
  `FINAL` access. Their model-specific contract and leakage tests passed.
- The Simulator operational-history exporter emits synthetic, versioned,
  seeded event rows with world, event time, lot, route-step and equipment facts
  where present. It explicitly excludes Oracle data. It does not emit a
  `DatasetVersion` or `SplitManifest`.
- DEP-048 remains the WP-SIM-003 producer predicate under CHG-088; it does not
  imply ML readiness or downstream dataset acceptance.

## Verification executed on this head

```text
PYTHONPATH=services/manufacturing-simulator/src:services/manufacturing-core/src:packages/contracts/src uv run --project ci --locked python -m pytest services/manufacturing-simulator/tests -q
578 passed in 12.69s

PYTHONPATH=services/ai-intelligence/src uv run --project ci --locked python -m pytest services/ai-intelligence/tests/test_m1_predictive.py services/ai-intelligence/tests/test_m2_predictive.py services/ai-intelligence/tests/test_m3_predictive.py -q
30 passed in 0.70s

PYTHONPATH=services/ai-intelligence/src uv run --project ci --locked python -m pytest services/ai-intelligence/tests -m 'not integration' -q
175 passed, 1 deselected in 5.25s

projectctl validate
PASS

PYTHONPATH=tools/mfgctl/src python -m mfgctl trace drift --strict
No drift
```

The separate live Vision-to-RCA SeaweedFS integration result is recorded in
`evidence/WP-AI-003/`. A broad AI test invocation without the live object-store
environment was not treated as an integration result.

## Remaining integration facts

The current raw operational history is not enough to construct all three
model-specific training datasets without additional canonical producer facts:

- The M2 contract requires product-family and route-position context. The
  current scenario export has route-step and lot IDs, but no product-family
  definition.
- The M3 contract requires immutable serialized-component identity and
  component-level production/inspection history. The current Simulator scenario
  source is lot-level and has no serialized-component identity.
- M1 can consume equipment events, but a governed feature-window, target
  horizon and entity-group split mapping from ScenarioInstances to the M1
  `DatasetVersion` has not been implemented.

No component identities, product families, labels, split assignments or model
performance were synthesized to fill those gaps. These are producer/schema and
WP-ML-001 integration work; `READY`, `DONE` and evaluation claims are not
implied by this test record.
