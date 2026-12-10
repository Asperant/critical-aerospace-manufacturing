# WP-ML-005 real JetStream publication slice — 2026-12-10

- Tested commit: `e72c93ce12a388d87eac17dda8ad3116b047bb38`.
- Base/current main at test time: `42a900382c23a63a9502ea2e2b70ebb24cc23b7b`.
- Test: `ci/integration/test_prediction_publication.py`.
- Result: **1 passed** against a disposable local NATS JetStream `2.10.22-alpine`
  container. The test attached to the configured stream covering the canonical subject, published a schema-valid `PredictionGenerated`, retried
  the same event ID, verified JetStream retained one message, read and checked
  the persisted envelope/payload, acknowledged it, and confirmed no duplicate
  delivery. The container was removed after the run.
- Ruff, Pyright, static ratchet, architecture boundaries, test strategy, and
  contract registry validation passed. The focused contract/registry suite on
  current main passed 113 tests.

This is transport-boundary integration evidence only. It does not establish a
durable outbox, live production broker, deployed model-serving process, M1/M2/M3
inference, MLflow ModelPackage resolution, or model behavior/evaluation. The
follow-up implementation is not yet merged; no DONE transition is claimed.

## Pull request CI on 2026-12-10

At PR head `8fe97a011e2accb5bd49199ef7c1c80cbbb599bc` (including main
`42a900382c23a63a9502ea2e2b70ebb24cc23b7b`), the dedicated
`PredictionGenerated real JetStream publication (WP-ML-005)` CI step passed
in run `48549800841`. Aggregate CI did not pass: the unrelated WP-TWIN-002
browser acceptance received HTTP 503, and PR impact validation found the
missing `Requirements` field. That field is now present on PR #414; aggregate
CI must pass on a new head before merge.
