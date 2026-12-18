# WP-GOV-001 — dependency precision baseline reconciliation

Current canonical revision: `542547a7cc28e6e1e5aaa096e04228b8762284be`.

CHG-088 governs the DEP-048 producer predicate and supplies an exact
`precise_requirement`; the change does not alter dependency graph shape. The
validator therefore removes DEP-048 from `PRECISION_MISSING`. Comparing the
current validator result with the prior expected set showed exactly one
removed finding: DEP-048. The expected count is now 158, and the test asserts
that DEP-048 and the previously bound DEP-066, DEP-076 and DEP-107 are absent.

The same validation work found that an unavailable dependency catalog could
reach AUTO_NEXT's static projection and crash while reading `.nodes`. The
projection now treats a missing dependency catalog as invalid, and startability
returns `CANONICAL_CATALOG_INVALID` (BLOCK). This preserves fail-closed behavior.

Verification is recorded by the passing projectctl dependency and execution
queue tests and full projectctl suite on the PR head; no Plane lifecycle state
was read or changed as part of this correction.
