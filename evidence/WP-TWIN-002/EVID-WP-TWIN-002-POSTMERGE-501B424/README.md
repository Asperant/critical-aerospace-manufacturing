# EVID-WP-TWIN-002-POSTMERGE-501B424

WP-scoped post-merge evidence for `501b424605a37ddc20765484c54c9045e8a030b1`. The implementation lineage includes PR #275 (Twin freshness/projection), PR #294 (actual broker restart recovery) and PR #295 (ACK-pending race hardening).

The earlier failed exact-main CI run 47779373975 is preserved in the validation narrative. PR #295 corrected the condition before the fresh CI run; the corrected source passed real integration and browser acceptance.

This bundle includes WP-local sources and evidence only. Global trace registry and coverage are validated by `post.trace` against the recorded exact main SHA and are intentionally not pinned as bundle artifacts. Broader AV-SCEN-07 outage target, AV-SCEN-01/09, BENCH-PERF-CORE, final evaluation and DEP-035 remain pending.
