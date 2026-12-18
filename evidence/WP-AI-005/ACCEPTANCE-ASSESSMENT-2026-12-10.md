# WP-AI-005 post-merge acceptance assessment — 2026-12-10

**Validated main:** `b9ff164d322b1a47f398e23b39c76a97ce55016a`

**Technical closure / merge commit:** `b9ff164d322b1a47f398e23b39c76a97ce55016a` (PR #378)

## Selected work-package DoD

| Criterion | Result | Evidence and reasoning |
|---|---|---|
| DOD-WP-01 | PASS | The provider abstraction, versioned AIBehaviorBundle, bounded injected provider call, deterministic non-LLM baseline and field-level egress audit are present. Real adapters and trusted attestation producers are intentionally not claimed as implemented. |
| DOD-WP-02 | PASS | FR-AI-011, NFR-REP-009 and NFR-SEC-009 have implementation references in the trace registry. Coverage remains `ALLOCATED` and evidence remains `NOT_YET_EXECUTED`; no evaluation result is overstated. Trace drift and validation pass on exact main. |
| DOD-WP-03 | PASS | Exact-main `ci` run 48553597036, `projectctl-full-regression` run 48553596796 and `release` run 48553596722 all succeeded on the validated main SHA. |
| DOD-WP-04 | PASS | The focused 32-test suite covers denied/unattested payloads, provider/model mismatch, invalid responses, timeout, sanitized provider failures, unknown evidence and abstention. Current-main Ruff and Pyright pass. |
| DOD-WP-06 | N/A | This package supplies a library boundary, not a deployed endpoint or independently operated runtime. Health and metrics are owned by service composition; see `services/ai-intelligence/README.md`. |
| DOD-WP-07 | PASS | The AI service README documents the provider boundary, required field attestations, failure behavior, deterministic baseline and composition responsibilities. |
| DOD-WP-12 | PASS | Evidence distinguishes deterministic component tests from real provider/evaluation evidence and makes no factory-performance, model-quality or external-egress claim. |

## Verification on exact main

- Main SHA: `b9ff164d322b1a47f398e23b39c76a97ce55016a`.
- Required workflows: `ci` 48553597036, `projectctl-full-regression` 48553596796, and `release` 48553596722 — all SUCCESS on that SHA.
- Focused provider/baseline/egress suite: 32 passed.
- Ruff: passed. Pyright: 0 errors, 0 warnings, 0 informations.
- Trace strict drift: no drift. Trace validation: PASS, 306 requirements / 3,233 edges.
- `projectctl validate`: PASS; existing canonical source-gap diagnostics remain warnings.

## Remaining acceptance work

No approved remote/local provider adapter or trusted source/rights attestation producer is connected to the orchestrator composition. No real external egress or AV-SCEN-11 run was performed. `NFR-SEC-009` has no measured observation, and the repeated-trial/aggregate uncertainty study for `NFR-REP-009` remains unexecuted. These remain required owner/integration/evaluation work; this assessment does not claim full WP acceptance or a DONE transition.
