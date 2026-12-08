# WP-HITL-001 registered current-main component checks

This run tested source revision `bfd4f86d737d754e6dbc96a0d0ea3277f2a826e2` with current main `0b75e4af35770b0f4b805e76bf5b1ce69545d689`. The authority-policy unit suite passed 31 tests, Pyright reported zero issues, Ruff and static ratchet passed, test-strategy validation passed with 213 test files and 73 suites, and `projectctl startability WP-HITL-001` returned STARTABLE.

One initial local pytest attempt omitted the CI `PYTHONPATH` and failed before test collection because `pytest_quarantine` was not importable. That attempt is preserved; the corrected CI-equivalent command passed.

GitHub CI, AV-SCEN-01, AV-SCEN-04 and BENCH-RQ3-001 were not run. The separate AuthorityPolicy package still needs real Automation enforcement and trusted-source integration. This is component evidence, not DONE evidence.

Captured command logs have trailing whitespace normalized for repository diff hygiene; result lines and warnings are retained.
