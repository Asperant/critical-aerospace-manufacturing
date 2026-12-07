# WP-TWIN-002 current-main validation — 2026-12-07

- Current `origin/main`: `501b424605a37ddc20765484c54c9045e8a030b1`.
- Tested main revision: `501b424605a37ddc20765484c54c9045e8a030b1`; technical closure PR #295, including PR #294's real broker restart test.
- Required exact-main workflows: `ci` 47781777713, `projectctl-full-regression` 47781777656, and `release` 47781777666; all concluded `success` on this SHA.
- Main CI's real integration job passed the disposable PostgreSQL/JetStream broker-recovery test, Core outbox to durable Twin projection path, and real BFF stale-state browser acceptance.

Focused local validation of the final test source (branch head `a175cf7ff74d3064620a66bbb532d4a118e403c5`, same source tree later squash-merged as the recorded main SHA) used disposable PostgreSQL 18 and NATS JetStream containers. The real broker-recovery test passed twice. The run asserts exactly three applied-event ledger records and three projection entities after recovery.

Post-merge trace validation passed at this exact main revision: 306 requirements and 3,093 edges. `cap_trace drift --strict` reported no drift between the trace registry and the RTM. Static ratchet reported no new findings; test strategy covered 205 test files in 66 suites with zero violations; Ruff lint and format checks passed.

The preceding main commit `676c70f8d1518e2f80a2e68bda6ff1f38e3dae79` had a real CI failure (run 47779373975): the broker-recovery acceptance timed out with one ACK still pending. That failed result was preserved, fixed by PR #295, and followed by the fresh successful required workflows above; no unchanged failure was retried.

This evidence is WP-scoped. It does not claim AV-SCEN-07's five-minute outage/drain target, AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation, or DEP-035 integration readiness.
