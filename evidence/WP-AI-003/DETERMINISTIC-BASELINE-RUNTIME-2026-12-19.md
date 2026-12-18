# Deterministic RCA baseline runtime evidence

Date: 2026-12-19
Work package: WP-AI-003
Main revision tested: `ec439a42ab48e1ca7b9749efc3ab55e1d60b94d6`
Verification family: DEP-073 supporting evidence; TEST-AI-OUTPUT

## Executed verification

```text
PYTHONPATH=services/ai-intelligence/src:packages/contracts/src:packages/rag-corpus-registry/src \
  uv run --project ci --locked python -m pytest -q \
  services/ai-intelligence/tests/test_orchestrator_baseline.py
```

Result: **2 passed in 4.03s**.

The tests exercised the deterministic triage baseline through the trusted AI
orchestrator. The baseline did not estimate provider tokens, call an LLM, or
dispatch tools; the run still passed trusted actor/context binding and structured
output validation. Negative cases reject a case/context mismatch, invalid output
schema, and an unsupported RCA policy. The output remains informational and has no
manufacturing mutation or protected-action authority.

## Acceptance boundary

This supports the soft DEP-073 deterministic-provider fallback criterion. It does
not establish live Core/Twin tool integration (DEP-067), the later ActionProposal
contract obligation (DEP-077), AV-SCEN-03, RQ-1 benchmark acceptance, or WP-AI-003
DONE. Existing live Vision-to-RCA evidence remains separately recorded in
`S7-VISION-RCA-LIVE-INTEGRATION-2026-12-17.md`; that isolated mapper run is not the
complete RCA runtime path.
