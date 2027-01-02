# WP-TEST-006 local source-validation slice

Run: `RUN-WP-TEST-006-SOURCE-VALIDATION-20270102-PR832-R1`
Candidate source tree before evidence files: `a0cc7b9a103e088457b0e0b9188b192145414aa2`
Worktree branch: `wp/WP-TEST-006-validation-contract`
Branch head before merge: `d250be2147ae8eb70caf070ef895aacc4e3b30ec`
Current main included: `6790ba65cdc2de549d60b6fab56daf5bdbe163f4`

## What this verifies

The current main implementation publishes authenticated GET routes for Scheduler recovery plans and Schedule Validator evidence. `tools/e2e/tests/test_probes.py` parses the actual producer source and requires an `app.get` registration with the expected query parameters. The previous path-substring assertion could pass on the Scheduler POST registration. Route-removal mutation evidence shows that the new assertion fails when the GET route is removed even though the path string remains.

Focused probe/preflight tests passed (189); the complete `tools/e2e/tests` suite passed (347). Ruff, format, Pyright, architecture-boundary and test-strategy checks passed. The in-process auth check used the real FastAPI application route functions with a fake verifier and stub stores: anonymous reads received 401 and bound reads received 200. No evidence rows existed, so the response payload contract itself was not exercised.

Raw command output is gzip-compressed beside this README. `record.json` binds the results to the source tree and records the failed `projectctl check-done` result honestly. `manifest.json` lists artifact hashes and sizes.

## Limits

This is a local source-validation slice, not E2E-01 acceptance. It did not start services or containers and did not produce or verify real producer evidence. `E2E-SCENARIO-01` remains `NOT_FROZEN`; no dry-run report and no formal E2E-RUN-A/B/C exists. `09_change/CHG-162.yaml` remains DRAFT. Integration CI and post-merge validation remain pending. WP-TEST-006 is incomplete; no DONE claim is made.
