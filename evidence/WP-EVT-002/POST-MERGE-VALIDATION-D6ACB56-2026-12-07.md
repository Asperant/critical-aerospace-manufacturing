# WP-EVT-002 post-merge validation — 2026-12-07

This is a partial validation record for PR #303, merged to `main` at
`d6acb5654198c183c0162674b046e28b3f07d1e3`. The PR branch head was
`9f311989a6c682159a40ae337d801df209281f33`. PR #303 updates WP-scoped
evidence, trace links and the approved CHG-023 scope projection; it does not
add executable product code.

## Exact merged-main checks

All three main workflows completed successfully on the exact merge SHA:

| Workflow | Run | Result |
|---|---:|---|
| `ci` | [47820987157](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47820987157) | success |
| `projectctl-full-regression` | [47820987190](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47820987190) | success |
| `release` | [47820987163](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47820987163) | success |

Repository-local validation was also run with `HEAD` at the exact merge SHA:

- `PYTHONPATH=tools/trace/src python -m cap_trace validate --json` — PASS,
  TL-01 through TL-12, zero findings.
- `PYTHONPATH=tools/trace/src python -m cap_trace drift --strict` — PASS, no
  drift between the trace registry and RTM §17.
- `PYTHONPATH=tools/projectctl/src projectctl validate --json` — PASS, offline
  source-consistency validation only.

The real envelope and Core outbox → NATS JetStream → Twin integration tests
remain in run record
[`RUN-EVT-002-CURRENT-MAIN-FA1115F-20261207.json`](RUN-EVT-002-CURRENT-MAIN-FA1115F-20261207.json):
181 envelope tests and two disposable PostgreSQL/JetStream integration tests
passed on source main `fa1115f26da69db0b2a0da1ff479dcea1d964647`. Those results
are not represented as having run a second time on `d6acb56`; PR #303 changed
evidence and trace metadata, not the tested runtime implementation.

## Acceptance disposition

`projectctl check-done WP-EVT-002` on `d6acb56` returned `UNKNOWN` with
`Post-merge evidence is missing`. Full WP acceptance is still pending:

- DOD-WP-01: HTTP/BFF binding lacks an approved Core route/wire/context binding;
  the Temporal workflow/activity binding is owned by WP-AUTO-001 / Batuhan.
- DOD-WP-06: broker-path cross-world rejection, `TEST-OBS-TRACEPROP`, formal
  persisted-time evidence and broader consumer propagation remain unverified.
- DOD-WP-07: the unavailable HTTP and Temporal runtime paths prevent accepting
  their operational guidance.

The remaining BFF and Temporal obligations are not implemented here. No
post-merge `cap.post-merge-evidence/v1` PASS, full WP acceptance, Plane lifecycle
transition or DONE claim is made by this partial record.
