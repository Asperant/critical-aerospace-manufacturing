# DN-HITL-POLICY component readiness — 2026-12-08

This artifact records `COMPONENT_READY` for the exact canonical output node
`DN-HITL-POLICY`, produced by WP-HITL-001 and PR #344. The bound current-main
revision is `aec76ac036412bcd2062616ddcbcae5248bc514f`; the producer merge is
`17c80925e64307cd01388e465fbbdc70df72248d`.

The versioned `HITL-AUTHORITY` policy artifact defines L0–L4 authority levels
and deterministic action classifications. The immutable evaluator takes a
typed trusted context with no model-output or requested-authority field. Its
component tests cover malformed and stale contexts, unknown actions and
versions, wrong worlds, policy-input escalation attempts, failed L2 gates,
hard human-required actions, dual approval classification and AI break-glass
denial.

Current-main focused verification passed: 31 policy tests, Pyright with zero
errors/warnings/information, Ruff check and format check. Exact-main CI run
47984978259 executed the authority-policy test and typing step successfully;
the companion `projectctl-full-regression` run 47984978232 and `release` run
47984978247 also succeeded on the same main revision. Full command output is in
`evidence/WP-HITL-001/LOCAL-RUN-HITL-001-CURRENT-MAIN-AEC76AC-20261208/`.

This readiness is limited to the deterministic policy component. The package
does not authenticate context facts, persist approval records, authorize an
identity, mutate Core or execute commands. AV-SCEN-01, AV-SCEN-04 and
BENCH-RQ3-001 remain unexecuted. DEP-076 requires only this `COMPONENT_READY`
level at START; later integration and evaluation gates remain unchanged.
WP-HITL-001 remains `VALIDATING`, not DONE.
