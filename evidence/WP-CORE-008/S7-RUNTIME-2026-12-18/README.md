# S7 facility state runtime acceptance — 2026-12-18

Isolated Compose project: `cap-s7-acceptance-20261218`.

The real authenticated Playwright suite (`services/command-center-web/e2e/demo-runtime.spec.ts`) passed on the final recovery stage. It asserted `GET /v1/facility-state` returned HTTP 200, `meta.freshness=FRESH`, authenticated actor/session, lot rendering, active hold and quality excursion rendering, and blocked dispatch under the existing hold.

The stale-stage Playwright run also passed. It asserted HTTP 200 with `meta.freshness=STALE`, rendered the stale warning, and verified no FRESH label was visible. The durable snapshot was a real, complete, unexpired Core cut for the exact `DEMO-WORLD` / `PRIMARY` scope; only Twin's revision and snapshot projection statuses were deliberately invalidated for this negative-path acceptance. The Twin worker was paused only inside this isolated Compose project during that check.

After Twin restarted, its zero-backlog/no-gap observation cleared the stale revision. Authenticated Core reconciliation refreshed the durable facility snapshot. PostgreSQL then showed `projection_revision.status=FRESH`, `facility_snapshot.projection_status=FRESH`, `freshness_status=FRESH`, `completeness_status=COMPLETE`, and the same latest simulator run identity. The recovery browser result confirms HTTP 200 and FRESH UI rendering.

The recovery fix addresses two observed causes: the BFF previously discarded a complete last-known snapshot when Twin reported STALE, and Twin rejected a newly authenticated same-revision cut after invalidation. Revalidation now accepts only matching semantic facts under the same revision, with refreshed observation/freshness metadata; contradictory facts remain rejected. Twin clears STALE only when the broker reports zero pending deliveries and no unresolved projection gap.

Twin and BFF ran from the same locally built `cap-platform/demo-runtime:0.1.0` image, manifest digest `sha256:57f7b06a089db25c4cb645fdaba2482bb8ef41ed9b332b5710497c721ec5df28`. No fixture data was used for browser acceptance.

Artifacts:

- `browser-stale-result.json` and `browser-stale.png`
- `browser-recovery-result.json` and `browser-recovery.png`

Focused code tests are recorded with the S7 checkpoint; this artifact records live runtime/browser evidence only.
