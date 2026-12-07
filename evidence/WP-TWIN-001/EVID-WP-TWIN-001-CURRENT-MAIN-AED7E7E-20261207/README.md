# WP-TWIN-001 current-main evidence bundle

This bundle binds current-main non-integration and PostgreSQL projection tests
at `aed7e7e3378468519ebc84f9b2fa2ea17378b999`, trace validation, and current-main
CI. It reuses the successful real Core outbox → JetStream → Twin integration run
from `fc09dda1b3c3ba319c035e72b863267e35301a9a` only because the relevant product
and integration-test paths are unchanged. The interrupted current-main retry is
retained as NOT_EXECUTED and is not counted as a pass.

The bundle does not claim AV-SCEN-01/E2E-01, EV-L5, deployed service identity,
all event-family acceptance, global runtime readiness, or real-factory evidence.
