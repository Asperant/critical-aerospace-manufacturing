# RCA v2 authenticated application binding component

- Work package: `WP-AI-003`
- Change: `CHG-156`
- Source revision: `d08c78e0`
- Runtime mode: local application/component tests
- Whole-WP acceptance: `NOT_ESTABLISHED`

## Executed verification

Command:

```sh
PYTHONPATH=ci:ci/scripts:services/ai-intelligence/src:packages/contracts/src:packages/rag-corpus-registry/src:packages/service-auth/src:packages/artifacts/src \
  uv run --project ci --locked python -m pytest \
  -c services/ai-intelligence/pyproject.toml \
  services/ai-intelligence/tests/test_application.py -q -p pytest_quarantine
```

Result: `19 passed`.

AI Intelligence Pyright: `0 errors, 0 warnings, 0 informations`.
Ruff lint and format checks and `git diff --check`: PASS.

The tests exercise strict v2 request validation, exact service scope and signed
actor binding, idempotent durable replay, caller-evidence rejection, conditional
route registration, exact output world/incident/revision binding, and fail-closed
handling of output binding mismatches. `BoundRcaInvocationHandler` maps verified
actor/world context and server-resolved operational context into the existing
RCA caller port.

## Claim boundary

The `/v2/agent-runs` route is registered only when the application is given a
trusted RCA handler. `app_from_environment` does not supply that handler, so
this component does not expose a production RCA route. The rights-filtered
`RcaProviderCaller` has a separate merged component check using in-memory
Qdrant and a malicious test provider; that is not a live provider/Qdrant run.

Production provider and run-grant/task-policy composition, live Qdrant
configuration, BFF v2 consumer binding, integrated prompt-injection and rights
acceptance, AV-SCEN-03, and whole-WP acceptance remain pending. No evaluation
labels, scores, or production evidence are asserted here.
