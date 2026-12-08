# Approval freshness semantics (WP-HITL-003)

Canonical requirements: `FR-HITL-006` and `NFR-REL-002`.

`cap_approval_freshness.verify_for_execution` checks the expiry window, asks an
injected verifier to compare the approved binding with the current execution
binding, and atomically reserves the approval nonce digest before returning
`FRESH_AND_UNREPLAYED`. Failures return stable reason codes and never include
the raw nonce or storage exception details.

The caller must provide an explicit maximum validity for each L0–L4 risk class.
The Master Project Specification defers the exact durations, so this package has
no built-in values. Test fixtures use short values solely to exercise the
mechanics; they are not policy recommendations or production configuration.

`NonceReplayStore` is a port for durable, atomic single-use reservation. The
in-memory store in the tests is only a concurrency test double. No production
store or automation runtime is implemented here. The deployed execution path
must supply a durable store and call this check immediately before the protected
effect, using the exact binding verifier and current context. A passing freshness
result does not replace authenticated identity, policy, authorization, action
binding or effect verification.

Focused local checks:

```bash
PYTHONPATH=packages/approval-freshness/src \
  ci/.venv/bin/python -m pytest packages/approval-freshness/tests -q
ci/.venv/bin/ruff check packages/approval-freshness
ci/.venv/bin/ruff format --check packages/approval-freshness
ci/.venv/bin/pyright --project packages/approval-freshness/pyrightconfig.json
```

The package tests are registered in `ci/test-strategy.json` and run by the
`Approval freshness tests and typing (WP-HITL-003)` CI step. AV-SCEN-04,
AV-SCEN-10, BENCH-RQ3-001 and durable runtime acceptance remain unexecuted;
this component evidence does not establish WP completion.
