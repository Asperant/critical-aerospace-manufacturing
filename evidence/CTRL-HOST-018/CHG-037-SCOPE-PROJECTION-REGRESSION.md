# CHG-037 shared-source scope projection regression

Date: 2026-12-18  
Control: `CTRL-HOST-018` / `CHG-037`  
Branch: `control/CTRL-HOST-018-merged-wait-scope`

## Root cause

The required T1 unit run on the S7 integration head failed the generated-policy
pinning test. A product-scoped edit to the shared WBS changed its whole-file
SHA-256, causing the legacy CHG-034 merged-binding validator to reject entries
whose producer and consumer scope projections were unchanged. CHG-037 supersedes
that whole-file slot gate and requires slot evaluation to react to relevant
product scope changes while retaining the registry and audit history.

## Change

For the shared RTM and WBS documents, binding validation now relies on the exact
producer and consumer scope projection digests already bound into each mapping.
Other canonical provenance paths still require exact source-manifest hash
equality. An actual producer or consumer projection change continues to fail
closed. No lifecycle, readiness, dependency, Plane state or live deployment was
modified.

## Verification

```text
uv run --project ci --locked python -m pytest \
  tools/host/plane-transition/test_merged_binding_wait.py \
  tools/host/plane-transition/test_recovery.py::PolicyPinningTests::test_generated_policy_pins_the_recovery_sources -q
17 passed

PYTHONPATH=ci:ci/scripts uv run --project ci --locked python -m pytest \
  evidence/CTRL-HOST-031/tests -q -p pytest_quarantine
6 passed

uv run --project ci --locked python -m unittest discover \
  -s tools/host/plane-transition -p 'test_*.py'
315 passed

uv run --project ci --locked ruff check \
  tools/host/plane-transition/auto_next.py \
  tools/host/plane-transition/test_merged_binding_wait.py
PASS

uv run --project ci --locked ruff format --check \
  tools/host/plane-transition/auto_next.py \
  tools/host/plane-transition/test_merged_binding_wait.py
PASS
```

The test verifies stale shared-file provenance is tolerated only while the
bound scopes match; changing a producer scope still raises
`MERGED_BINDING_PROVENANCE_INVALID`.
