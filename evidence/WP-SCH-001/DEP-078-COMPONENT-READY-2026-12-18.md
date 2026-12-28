# DEP-078 readiness: DN-SCH-HEUR → DN-SCH-DYN

Predicate (05, unchanged): CAPABILITY / HARD / START at COMPONENT_READY, fallback F2, unblock evidence
"heuristic baselines on generated instances", precise requirement "FIFO before CP-SAT (F2)". Producer and
consumer owner: Batuhan Kaya. This change moves only the DEP-078 status from NOT_READY to READY.

Bound to `origin/main` `6f6098004ce08ed21e2fbfc4a458367de46f3a3e`,
`services/scheduler-service` tree `822ce4f9954604428d21e67d13180ee6bbca251a`.

| Predicate element | Fact at that revision |
|---|---|
| Heuristic baselines | `manufacturing_scheduler.POLICIES`, `SCH-B1`..`SCH-B5` (FIFO, EDD, CR, SPT, SRPT); `policies.py` `6d8f271`, `baselines.py` `fd92645` |
| Generated instances | `generate(OfflineInstanceConfig, seed)`, generator `1.0.0`; `instances.py` `c96cd18` |
| Baselines on generated instances | `test_one_instance_feeds_all_five_rules_in_any_call_order` (`test_instances.py` `de2e1cb`): over generated seeds and decision ticks, all five rules give the same decisions in either call order, leave the jobs unchanged, rank exactly the released jobs and select only when one exists |
| Rule correctness | hand-calculated rankings, tie-breaking, release boundary and purity in `test_policies.py` `3602c59` |
| FIFO before CP-SAT | baselines merged 2026-10-28 (#181, `2e3452cd`); CP-SAT merged 2026-12-10 (#411, `0bf34a86`) |

## COMPONENT_READY: component suite green in CI

Main push run `50334796308` at the bound revision, job `155271659747` (`t1-unit`), step "Scheduler dispatch
baselines unit/property tests and typing (WP-SCH-001)", success. Python 3.11.16, pytest 8.3.3,
`ci/uv.lock` `0ed8395`. Result lines, in the step's command order:

```text
490 passed in 4.63s                              (services/scheduler-service/tests)
6 passed in 1.83s                                (evidence/WP-SCH-001/tests)
0 errors, 0 warnings, 0 informations             (pyright, scheduler-service)
```

SHA-256 of the job log as downloaded on 2026-12-18: `dd16f793b1b88c771a60f9765d95920eda863dfa5732299fcf1e15999390ccb6`.
GitHub does not keep job logs indefinitely; the lines above are the retained excerpt.

A separate local run of `test_baselines.py`, `test_instances.py` and `test_policies.py` on the same revision
(Python 3.11.16, Linux 7.0.0-43-generic x86_64, 2026-12-18T17:27:59Z to 17:28:15Z) gave `48 passed in 8.49s`,
exit 0, output SHA-256 `27f049eff3cde30994164bf8d55f798fd96a0260d0de81cb10d479dd2b749694`.

## What DN-SCH-DYN consumes

`POLICIES[id].select(DispatchContext) -> DispatchDecision`, the `DispatchJob` and `DispatchContext` models, and
`generate` with `OfflineInstanceConfig` for development instances. `manufacturing_scheduler` is an offline
library: no server, store or Core access, no production constraint validation, nothing executed.

## Limits

- Synthetic offline instances only. No campaign, benchmark or research comparison; every baseline record stays
  `IMPLEMENTED` and `NOT_FROZEN`.
- Not INTEGRATION or EVALUATION evidence, and no governed release, environment or hardware identity.
- Does not accept any WP-SCH-001 deliverable as DONE, and says nothing about WP-SCH-004 work or its later-stage
  gates (DEP-079, DEP-080, DEP-081 and the rest).
- No edge-specific owner statement is recorded here. The assessment was prepared by Claude Code and reaches main
  only through the owner's pull request.
