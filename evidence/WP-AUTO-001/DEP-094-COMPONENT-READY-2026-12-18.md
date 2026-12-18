# DEP-094 readiness: DN-AUTO-DESIGN → DN-AUTO-DURABLE

Predicate (05, unchanged): CAPABILITY / HARD / START at COMPONENT_READY, no fallback, unblock evidence
"workflow tests with stub activities". Producer and consumer owner: Batuhan Kaya. This change binds the
`precise_requirement` that was null and moves the status from NOT_READY to READY. Kind, strength, stage,
readiness, unblock text and fallback are unchanged.

Bound to `origin/main` `e6c08f6697df49b5ef2cd80ed9f1ebf7a5d2d3f5` (merge of PR #496), tree
`595df6628a3e1ba8c3602d70ed4ae0947b1a04ef`, `services/automation` tree `6b868047d030d356972e03c76efe8acf270b8f4d`.

## COMPONENT_READY: component suite green in CI

Main push run `50361316209`, job `155363819464` (`t1-unit`), step "Automation pre-execution revalidation tests
and typing (WP-AUTO-003)", which runs all of `services/automation/tests` and its Pyright project. Job completed
2026-12-18T18:36:37Z, success. Python 3.11.16, pytest 8.3.3, `ci/uv.lock` `0ed8395`.

```text
516 passed in 2.45s                       (services/automation/tests)
0 errors, 0 warnings, 0 informations      (pyright, automation)
```

SHA-256 of the job log as downloaded on 2026-12-18:
`6bac7639ee293a31b849b182740f4576c9cf0675b6793cf10fe97701e6cf1ff4`. GitHub does not keep job logs
indefinitely; the lines above are the retained excerpt. The step reports counts, not test names; the workflow
design tests named below are in the directory it ran.

Also at this revision: release run `50361316328` succeeded, and `projectctl-full-regression` run `50361316446`
succeeded (2026-12-18T18:38:05Z). Main has since advanced to `3f29b11b71cd94c927e2c7ec64a6843f48591f71` (#497,
scheduler only); the `services/automation` tree there is the same.

## What DN-AUTO-DURABLE consumes

`automation.run_protected_action` (`workflow.py` blob `41ca73e`): `ActionBinding`; `WorkflowActivities`
(`validate`, `request_approval`, `submit` returning `SubmitReport`, `verify`); `WorkflowRuntime` (`now`,
`next_signal`) with `Signal`; `ApprovalRequester`; caller-stated approval timeout and `VerificationPolicy`;
`WorkflowResult` with lifecycle state, outcome or end reason, definition id and version, `initial_policy_revision`
and `submit_policy_revisions`.

## Safeguards exercised by the stub-activity tests (`test_workflow.py` blob `e712dfa`)

The policy, gate, guard and effect check are real; the ports under them, the clock, signals and approval request
are test doubles.

| Safeguard | Test (name, or its distinguishing part) |
|---|---|
| Exact command and schema | `test_a_malformed_start_raises_before_anything_runs`, `..._fails_the_published_schema_is_never_sent` |
| Approval | `..._cannot_authorize_ends_the_wait_without_a_send`, `..._early_wake_up_keeps_waiting...`, `..._do_not_move_the_approval_deadline`, `..._only_the_exact_signal_wakes...`, `..._stays_required_if_policy_relaxes` |
| Freshness and availability | `..._state_that_moved_during_the_wait...`, `..._denied_or_unavailable_policy...`, `..._unavailable_or_malformed_provider...` |
| Single send, unknown effect | `..._checked_a_bounded_number_of_times_and_not_resent`, `..._lost_response_completes_only_through...`, `..._failing_submit_activity...`, `..._malformed_verification_answer...`, `test_duplicate_wake_ups_send_once` |
| Cancellation | `..._cancel_before_the_send...`, `..._cancel_after_the_send...`, `..._later_instance_that_stops_claims_nothing...` |
| Policy provenance | `..._keeps_the_original_revision`, `..._newer_allowing_policy...`, `..._every_submit_attempt...`, `..._never_reaches_the_policy...` |

## Consumer-owned, not provided here

WP-AUTO-006 (FR-AUTO-011) owns, and this design does not provide: the approval request reference, the approval
identity the guard read, action and world identity on a never-sent result, links to approval and command records,
history timestamps, a query surface and a UI projection. WP-AUTO-002 owns the durable ledger, pre-issue effect
check and restart matrix; the design only documents that submit must not be auto-retried.

## Limits

- Stub activities and an in-process clock and signals. No Temporal, worker, persistence, restart or
  cross-process single-send evidence: not TEST-AUTO-WORKFLOW or TEST-AUTO-RESTART-001, and DEP-095 is untouched.
- No action-level cancellation, real adapter, approval request contract or decision notification.
- Accepts no WP-AUTO-001 deliverable as DONE.
- No owner statement is recorded here; the assessment reaches main only through the owner's pull request.
