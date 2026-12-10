# WP-UI-002 trace reconciliation — 2026-12-10

Requirements changed: `FR-UI-002` (trace realization and executed-run binding only; acceptance semantics are unchanged).

At source main `b9ff164d322b1a47f398e23b39c76a97ce55016a`, the FR-UI-002
trace now points to the implemented facility-state UI, BFF, and demo-runtime
surfaces and records the existing current-main-equivalent integration run as an
execution record. The run failed browser acceptance with HTTP 503 for
`GET /v1/facility-state?world_id=DEMO-WORLD`; it is not a pass or sealed evidence.
Accordingly, coverage is `IMPLEMENTED`, planning remains `VERIFY_PLANNED`,
evidence is `EVIDENCE_PENDING`, and `EVIDENCED_BY` remains empty.

The existing `EXERCISED_IN` entries AV-SCEN-01 and DEMO-GS01-001 remain
unexecuted. The historical 2026-12-08 checkpoint accurately described the trace
state at that time; this reconciliation closes its trace-update gap without
changing its recorded runtime findings.
