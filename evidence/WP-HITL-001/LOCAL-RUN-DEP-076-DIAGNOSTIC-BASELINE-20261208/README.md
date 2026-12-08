# WP-HITL-001 dependency diagnostic baseline correction

- Main revision: `aa9d138bd633513f78edf52383814e0136603ef3`
- Related exact-main regression run: `47992208214`
- Focused result: `test_dependency_baseline_and_findings` passed; Ruff check passed.

The merged DEP-076 evidence now provides the exact `COMPONENT_READY` precision
that removes it from `PRECISION_MISSING`. The test baseline is therefore 161,
and an explicit assertion protects DEP-076 from returning to that warning set.
This corrects the expected diagnostic count without changing dependency
validation behavior or weakening any error/readiness checks.
