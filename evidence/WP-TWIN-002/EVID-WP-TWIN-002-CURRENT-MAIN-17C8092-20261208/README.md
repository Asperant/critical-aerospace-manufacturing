# WP-TWIN-002 evidence bundle — exact main 17c8092

- Evidence ID: `EVID-WP-TWIN-002-CURRENT-MAIN-17C8092-20261208`
- Run: `RUN-TWIN-002-CURRENT-MAIN-17C8092-20261208`
- Validation main: `17c80925e64307cd01388e465fbbdc70df72248d`
- Technical closure: PR #295, merge `501b424605a37ddc20765484c54c9045e8a030b1`

The exact-main `ci`, projectctl regression and release runs passed. The T1 integration job was skipped by scope at 17c8092. The bundle separately retains the real PostgreSQL/NATS and browser acceptance at 4f56e32; the scoped Twin code and test files are unchanged through 17c8092. The test-strategy file changed only by adding WP-HITL-001 and WP-SEC-003 rows; this bundle binds its current hash. Broader scenario, outage-target and milestone acceptance remain pending.
