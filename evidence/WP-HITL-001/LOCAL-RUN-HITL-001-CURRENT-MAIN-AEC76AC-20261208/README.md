# WP-HITL-001 current-main component verification

These checks are bound to current main `aec76ac036412bcd2062616ddcbcae5248bc514f`.

- `policy-pytest.log`: focused AuthorityPolicy suite, 31 passed.
- `pyright.log`, `ruff-check.log`, `ruff-format.log`: package static checks.
- `trace-validate.log`, `trace-drift.log`: current-main trace validation.
- `projectctl-validation.summary.log`, `projectctl-validation.json.gz`: canonical validation result and full snapshot.
- `context.log`, `startability.log`: current WP context/startability.
- `dependent-ai004-context.log`, `dependent-ai004-startability-before-readiness.log`, `dependent-ai004-startability.log`: DEP-076 blocking before the readiness update and startable after it.
- `check-done-current.json`: WP-HITL-001 remains UNKNOWN because post-merge acceptance evidence is missing.
- `main-ci.json`, `main-projectctl-full.json`, `main-release.json`: exact-main GitHub Actions metadata.
- `run.json`: reproducible local command record and remaining integration obligations.

The component result supports DEP-076 `COMPONENT_READY` only. It does not
represent AV-SCEN-01/04 integration, BENCH-RQ3-001 evaluation, or WP completion.
