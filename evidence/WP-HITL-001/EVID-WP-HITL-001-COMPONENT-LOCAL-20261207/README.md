# WP-HITL-001 local component evidence

This evidence records the deterministic AuthorityPolicy artifact and evaluator
at source revision `19aca57a8218422b78276df9741ab342d8d1226a` (including current main through `f8d0b6a364b327c01d06e86c82c8adb584447fdc`).

The focused package suite passed 31 tests. Ruff lint, Ruff format check,
Pyright, projectctl validation, and canonical startability passed on this
revision. Project validation emitted existing `REQUIREMENT_FIELDS_MISSING`
advisories and exited successfully.

The test-strategy validator is blocked because
`packages/authority-policy/tests/test_policy.py` belongs to no declared suite.
The shared registration was left untouched because open PR #180 has a conflicting
edit to `ci/test-strategy.json`. Required GitHub CI and real Automation integration
were not run.

This is local component evidence only. AV-SCEN-01, AV-SCEN-04, BENCH-RQ3-001,
and integrated HITL execution remain pending; the package does not authenticate
context, create ApprovalRequest records, or execute commands. Exact command
outputs are in `../LOCAL-RUN-HITL-001-20261207/`.
