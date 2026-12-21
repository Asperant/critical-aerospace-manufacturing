# WP-CICD-005 — Release rollback capability: evidence

RUN-CICD-005-INT-001 (RESTORE-ROLLBACK-001, INTEGRATION `cap-platform`, shared host HP-AILAB-01):

| Step | Result |
|---|---|
| `rollback` REL-4f56e3202eb0 → REL-66272f5c5474 (2026-12-13) | **SUCCEEDED** in 505.96 s (≤ 1200 s). Preflight PASSED, schema SAME_SCHEMA `0007_lot_lineage`, migrate SKIPPED, rollout/health/REAL smoke PASSED. All six released services ran the target digests |
| roll-forward `deploy` back to REL-4f56e3202eb0 (2026-12-21) | **SUCCEEDED**, and the running digests match. The first attempt on 2026-12-13 was interrupted and left no record |

Limits:
- The 16 GiB envelope slice was not active (`profiles-envelope.txt`), so this is not acceptance on the accepted HardwareProfile, and the RTM `observed` value stays null.
- No WorkloadProfile scale is claimed.

`measurement.json` binds the release, environment, hardware profile and workload, and holds the SHA-256 of every file in the run.
