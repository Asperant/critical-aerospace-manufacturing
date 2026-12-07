# WP-EVT-005 scoped current-main DoD assessment — 2026-12-07

Accountable owner: Asrın Dündar

Assessment basis: implementation PR #280, technical commit `370b85bda7fc3867d6100de91b8eaae4f7f7a8c5`, squash merge/current main `9a51bbc9c1453310d6fe2c623171129f2f0e274a`, exact-main CI, current-main focused tests and trace validation.

This evidence closes the repository static architecture-boundary rule slice. It does not claim runtime service-identity authorization, deployed role bindings, or EV-L3 cross-service integration.

| Criterion | Result | Evidence and disposition |
|---|---|---|
| DOD-WP-01 | PASS | Contract-family owner/type and schema-root checks, Python and TypeScript service-source rules, negative tests and the `t1-static` CI integration are present. `repo:ci/scripts/check_architecture_boundaries.py` `repo:ci/tests/test_architecture_boundaries.py` `repo:.github/workflows/ci.yml` `repo:evidence/WP-EVT-005/SLICE1_ARCH_RULES.md` |
| DOD-WP-02 | PASS | The existing trace links the static boundary checker to FR-EVT-007 and records the limited static/role-binding surfaces. FR-EVT-007 remains `EVIDENCE_PENDING`; no EV-L3 or WP-SEC-002 acceptance is inferred. `repo:docs/03_Requirements_Traceability_Matrix.md` `repo:traceability/trace_edges.yaml` |
| DOD-WP-03 | PASS | `ci` 47739637892, `projectctl-full-regression` 47739637859 and `release` 47739637921 succeeded on exact main `9a51bbc9c1453310d6fe2c623171129f2f0e274a`. `repo:evidence/WP-EVT-005/CURRENT-MAIN-VALIDATION-2026-12-07.md` |
| DOD-WP-04 | PASS | Seven focused cases cover wrong registered producer, schema outside owner roots, unregistered producer, duplicate contract IDs, Python private DB/Core imports, TypeScript private DB imports and literal credentials. `repo:ci/tests/test_architecture_boundaries.py` |
| DOD-WP-06 | N/A | This WP adds a static repository/CI check, not a runtime capability or metric. `repo:ci/scripts/check_architecture_boundaries.py` `repo:evidence/WP-EVT-005/SLICE1_ARCH_RULES.md` |
| DOD-WP-07 | N/A | No runtime operator action was added. Checker invocation and coverage limits are documented. `repo:evidence/WP-EVT-005/SLICE1_ARCH_RULES.md` `repo:.github/workflows/ci.yml` |
| DOD-WP-12 | PASS | Synthetic invalid source and registry fixtures are checker tests only. No runtime identity, factory, aerospace-performance or certification result is claimed. `repo:ci/tests/test_architecture_boundaries.py` `repo:evidence/WP-EVT-005/SLICE1_ARCH_RULES.md` |

## Verification families and external acceptance

`TEST-ARCH-BOUNDARY` PASS: the focused suite passed 7 tests and the architecture checker passed on exact current main. Exact-main CI also passed the architecture-boundary static job.

`TEST-SEC-SVCID` was not executed by this WP. The WBS lists it under WP-EVT-005, while the higher-precedence RTM entry at `docs/03_Requirements_Traceability_Matrix.md` §19.15 assigns runtime service-identity acceptance to WP-SEC-002 and explicitly says it is not claimed by WP-EVT-005. No deployed identity, cross-schema authorization or runtime service-identity proof is inferred here.

FR-EVT-007 remains `EVIDENCE_PENDING`: this static rule set does not establish the full EV-L3 cross-service integration acceptance. The existing trace and this assessment preserve that boundary.

## Actual verification

- `uv run --project ci --locked python -m pytest ci/tests/test_architecture_boundaries.py -q`: 7 passed.
- `uv run --project ci --locked python ci/scripts/check_architecture_boundaries.py`: PASS.
- `uv run --project ci --locked python ci/scripts/check_test_strategy.py`: PASS, zero violations.
- Ruff check/format and Pyright for the changed checker: PASS; zero Pyright findings.
- `uv run --project ci --locked python ci/scripts/static_ratchet.py check`: PASS, no new static findings.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace validate --json`: PASS, zero findings.
- `PYTHONPATH=tools/trace/src python -B -m cap_trace drift --strict`: PASS, no drift.
- Exact-main `ci`, `projectctl-full-regression` and `release`: all successful on `9a51bbc9c1453310d6fe2c623171129f2f0e274a`.

## Canonical lifecycle note

The current static DoD and trace assessment is complete. The approved lifecycle evaluator also derives `TEST-SEC-SVCID` from the lower-precedence WBS verification list, although the RTM assigns that runtime family to WP-SEC-002. The WP remains lifecycle-pending until its scoped acceptance is reconciled through canonical authority; no external family is marked PASS here.
