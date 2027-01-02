# WP-AUTO-001 restart matrix — 2027-01-02

This evidence records the four opt-in worker-restart cases in
`services/automation/tests/test_temporal_restart_live.py` against the already-running
shared development Temporal service. The test made no Core or approval-service calls:
its submit, effect-read and approval activity ports are file-backed test doubles. The
four uniquely identified workflows completed and their histories replayed successfully.

- Source HEAD before the local test change: `7d1ed916e800fd2cad466cbabb5bcf5892885090`.
- Source tree at run time, before this evidence directory was added:
  `ef5343fa5dc4931ae47f29af51ca2d8704383b6f`.
- Candidate test file SHA-256:
  `51167a5f2584863b2bb776ebe89941cccbbb80f57adc32278fb39c78beecd756`.
- Target endpoint and namespace identity are in `temporal-service-identity.json`.
- Exact original output and run/workflow/action/task-queue identifiers are in
  `raw-output.log.txt`.
- The `candidate_tree` line in the wrapper portion of `raw-output.log.txt` is the
  pre-change index tree, because `git write-tree` reads the index and the test file
  was still unstaged. The corrected source candidate tree, computed with an isolated
  temporary index containing the exact test-file diff, is
  `ef5343fa5dc4931ae47f29af51ca2d8704383b6f`. The test-file SHA-256 above binds the
  executed file directly.
- Result: `4 passed in 23.83s`; all four histories replayed. `hang-before-send`
  correctly ended `MANUAL_INTERVENTION_REQUIRED` / `UNKNOWN_VERIFY_REQUIRED` with
  zero sends. The other three ended `COMPLETED` / `VERIFIED_SUCCESS` with one send.

Container image digest and ReleaseManifest identity are unavailable. The Docker API
was not readable by this account, and no ReleaseManifest was supplied for this
service. This evidence is a real Temporal persistence/restart observation, not a
release-identified deployment, Core/HITL integration, E2E-01, or full WP-AUTO-001
acceptance claim.
