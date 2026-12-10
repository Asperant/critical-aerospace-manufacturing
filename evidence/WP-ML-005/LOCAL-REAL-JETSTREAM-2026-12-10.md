# WP-ML-005 real JetStream publication slice — 2026-12-10

- Tested commit: `1b603752f37a7d61984c4294fd56d0c0bed63276`.
- Base/current main at test time: `6fd5fba3980de856eeadb8fedadc8d248f1661c8`.
- Test: `ci/integration/test_prediction_publication.py`.
- Result: **1 passed** against a disposable local NATS JetStream `2.10.22-alpine`
  container. The test published a schema-valid `PredictionGenerated`, retried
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
