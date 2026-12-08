# WP-UI-002 current-main integration observation — 2026-12-08

Current main: `e1f1d86e7d4641e091889d1fc09d4200bde2c1ec`.
Canonical context and `projectctl startability WP-UI-002` were retrieved on
this exact revision; the result is `STARTABLE`. The selected requirements are
`FR-UI-002` and `NFR-PERF-005`. DEP-105 is `READY` at START; DEP-106 remains a
later MILESTONE_EXIT integration gate.

## Observed integration run

GitHub CI run `48081664562` exercised the demo runtime and the browser acceptance
`services/command-center-web/e2e/demo-runtime.spec.ts`. Its head was
`f13b706c7df45e00745855fd2f10eb3885333798`, a WP-CORE-005 test-only branch.
The UI, Operations BFF, and demo-runtime source directories at that head are
byte-for-byte identical to current main `e1f1d86`; the current-main comparison
was checked before recording this observation.

The deterministic Core hold command, outbox publication, and Twin projection
checks passed in that run. The following browser request then failed:

```text
GET /v1/facility-state?world_id=DEMO-WORLD
expected HTTP 200; received HTTP 503
```

The test fails closed because the current Twin projection does not provide every
field required by `bff.facility-state.v1`. `TwinReader` raises
`SourceUnavailable` for partial lot or equipment state; the BFF maps that to
503 instead of filling values with demo defaults. This is consistent with the
existing WP-UI-002 closeout and does not constitute facility-state acceptance.

## Acceptance boundary and continuation

This is a real integration failure observation, not a PASS record. It does not
claim `AV-SCEN-01`, accepted `NFR-PERF-005` latency, or WP-UI-002 DONE. The
existing event payload schemas do not carry all required lot lifecycle,
execution, hold and route-position facts, and the current equipment projection
does not expose the required maintenance state. Adding those fields to the
closed event contracts or inventing fallback state would change semantics;
that work remains blocked on an approved canonical producer/contract path.

The run proves the current partial projection is rejected at the BFF boundary.
It does not identify which individual field caused the 503 in that particular
request, and no such field-level claim is made here.
