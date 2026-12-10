# Deterministic triage through the trusted orchestrator

- Added a no-LLM entry point to the existing bounded orchestrator for the typed deterministic triage baseline.
- The entry point accepts only a caller-supplied task policy with one `EVIDENCE_NORMALIZATION` phase and no required tools/counter-evidence; it fails closed for RCA or other policies.
- It requires `case_id` to match trusted run input, reuses run authorization and output-schema/reference validation, and preserves the baseline version and `DETERMINISTIC_NON_LLM` behavior label.
- It makes zero provider calls, reserves zero tool calls, and emits no tool trace. It does not create an RCA assessment or ActionProposal.

## Executed checks

- Orchestrator and baseline composition tests: 18 passed.
- Test strategy: PASS, 243 test files / 98 suites.
- Ruff: PASS.
- AI service Pyright: PASS, zero errors/warnings/informationals.

## Acceptance limits

These are component composition checks only. No canonical production triage task policy or application API is introduced here. DEP-065 still blocks AI-003/006 start until Selman's InspectionObservation contract, passing contract tests, and stable example fixture are published. This does not establish AV-SCEN-11, INSP-AI-BEHAVIOR, E2E-01, persistence, protected action execution, or WP-AI-005 DONE.
