# WP-TWIN-002 current-main validation — 2026-12-07

- Current `origin/main`: `fdc7dccd5b92b5d32a09872ab2ff5fba9a64f578`.
- Tested `HEAD`: `fdc7dccd5b92b5d32a09872ab2ff5fba9a64f578` (PR #275 merge).
- PR #275: `https://github.com/Asperant/critical-aerospace-manufacturing/pull/275`.
- The required `ci` (`47727395056`), `projectctl-full-regression` (`47727395199`),
  and `release` (`47727395180`) runs each concluded `success` on this exact SHA.
- Main CI's real integration job passed the actual Core/PostgreSQL/JetStream Twin
  projection path and the real BFF stale-state browser acceptance.

Focused local rerun on the exact merged revision used disposable PostgreSQL 18.6
and NATS JetStream containers with unique prefix
`cap-asrin-twin002-postmerge-20261207`:

```text
Twin non-integration suite: 23 passed, 6 deselected
Twin PostgreSQL integration suite: 6 passed
Core outbox → JetStream → durable Twin integration: 1 passed
```

Exact pytest targets were:

```text
uv run --project ci --locked python -m pytest -c services/operational-twin/pyproject.toml services/operational-twin/tests -m 'not integration' -q
uv run --project ci --locked python -m pytest -c services/operational-twin/pyproject.toml services/operational-twin/tests/test_postgres_projection.py -m integration -q
uv run --project ci --locked python -m pytest ci/integration/test_core_outbox_twin.py -m integration -q
```

Post-merge trace validation passed (306 requirements, 3,069 edges); strict trace
matrix drift check reported no drift. The disposable containers were removed after
the run. PR CI also passed Ruff, formatting, Pyright, static ratchet, and Compose
configuration checks.

This validation establishes the selected WP-level implementation and test slice.
It does not claim AV-SCEN-07's five-minute broker outage/drain target,
BENCH-PERF-CORE, AV-SCEN-01/09, final evaluation evidence, or DEP-035 integration
readiness.
