# Current-main local verification artifacts

These outputs were collected in the Campaign 02 WP-AI-002 worktree after it
merged current main `aec76ac036412bcd2062616ddcbcae5248bc514f`.

- `pytest.log`: focused 21-test AI tool contract suite.
- `ruff-check.log`, `ruff-format.log`: focused Ruff checks.
- `pyright.log`: AI intelligence type check.
- `trace-validate.log`, `trace-drift.log`: trace validation against current main and strict drift check.
- `projectctl-validate.summary.log`, `projectctl-validate.json.gz`: canonical repository validation summary and full diagnostic snapshot.
- `context.log`, `startability.log`: canonical WP context and startability readback.
- `main-ci.json`, `main-projectctl-full.json`, `main-release.json`: exact-main GitHub Actions run metadata.

These are component/contract checks. They do not represent deployed transport
acceptance or AV-SCEN-01.
