# WP-TWIN-002 current-main validation — 2026-12-07

- Fetched current `origin/main`: `48b9f74c292c978f684395cf9ab7e86b05ff0a84`.
- Tested source tree: exact `main` commit `48b9f74c292c978f684395cf9ab7e86b05ff0a84` before this evidence-only branch.
- Technical closure: PR #295, merge SHA `501b424605a37ddc20765484c54c9045e8a030b1`.

## Focused real verification on current main

- Twin non-integration suite: **23 passed, 6 integration tests deselected**.
- Twin durable PostgreSQL projection suite (PostgreSQL 18): **6 passed**.
- Core outbox → NATS JetStream → durable Twin integration: **2 passed**.
- Real JetStream interruption and backlog recovery: **1 passed in 41.06 seconds**. The test exercises actual broker process loss/reconnect, durable delivery, persisted DEGRADED freshness until pending work drains, and return to FRESH.
- Run record: `evidence/WP-TWIN-002/RUN-TWIN-002-CURRENT-MAIN-48B9-20261207.json`.

The local run used disposable loopback PostgreSQL 18 and NATS JetStream with unique prefix `cap-twin002-main48b9-20261207h`; image digests and cleanup are recorded in the run record.

## Exact-current-main required workflows

All required workflows succeeded at `48b9f74c292c978f684395cf9ab7e86b05ff0a84`:

- CI: [47805028204](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47805028204)
- projectctl-full-regression: [47805028027](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47805028027)
- release: [47805028057](https://github.com/Asperant/critical-aerospace-manufacturing/actions/runs/47805028057)

The current-main CI run's integration job was skipped by changed-scope filtering because the intervening PR only refreshed evidence and trace. Separately, the successful exact-main CI run at technical closure `501b424605a37ddc20765484c54c9045e8a030b1` (run 47781777713) executed the real Core→JetStream→Twin integration and Core/Twin stale-state browser acceptance.

## Acceptance boundary

This refresh validates the selected WP implementation with current-main focused real persistence and broker recovery tests, current-main required workflows, and previously executed exact-main browser acceptance. It does not claim AV-SCEN-07's five-minute bounded outage/drain target, AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation or DEP-035 milestone readiness. Those requirement/scenario states remain pending at their applicable later gates. Test payloads are generated acceptance inputs, not factory observations.
