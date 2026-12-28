# AV-SCEN-04 approval-negative component verification

- Work package: `WP-TEST-003`
- Scenario: `AV-SCEN-04`
- Source main revision: `241caeecd6cd3b66ba4410c728bf249b70829edb`
- Run identity: `RUN-WP-TEST-003-AV04-COMPONENT-20261223`
- Runtime mode: `UNIT_AND_IN_PROCESS_COMPONENTS`
- Full scenario acceptance: `NOT_ESTABLISHED`

## Executed checks

Command, run from the source revision above:

```sh
PYTHONPATH='tools/demo-runtime/src:services/automation/src:services/automation/tests:packages/approval-freshness/src:packages/approval-audit/src:packages/approval-binding/src:packages/authority-policy/src:packages/event-consumer/src:packages/service-auth/src:packages/contracts/src' uv run --project ci --locked python -m pytest -c ci/pyproject.toml tools/demo-runtime/tests/test_wp_test_003.py services/automation/tests/test_workflow.py packages/approval-freshness/tests/test_freshness.py -q
```

Result: `92 passed in 0.59s`.

The run exercises the fail-closed scenario evaluator, Automation approval/expiry and no-effect gates, and approval freshness/replay checks. The tests use in-process service doubles and synthetic unit fixtures where their own test design specifies them.

## Claim boundary

This evidence verifies isolated AV-SCEN-04 components only. It does not prove a fresh approval through the deployed protected-action workflow, service-to-service authenticated initiation, real Temporal execution, integrated audit persistence, or end-to-end world isolation. It is not an AV-SCEN-04 PASS and does not satisfy WP-TEST-003's integrated scenario evidence requirement.
