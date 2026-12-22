# Authenticated component-level Simulator history export

Produced on 2026-12-19 by the current WP-SIM-007 exporter image in a one-shot, non-root container attached only to the isolated `cap-s7-history-export-20261219` Compose project. The exporter authenticated to that project's Keycloak realm as `cap-simulator-history` and queried Core through the read-only `core.simulator-identity-snapshot.v1` capability. It did not use fixtures or Oracle data.

## Artifact identity

- Change: CHG-099
- Exporter source commit: `59f04528` (`feat(sim): export canonical component operation history`)
- Contract: `simulator.operational-history-export.v3`
- Scenario: `core-bound-component-history@1.0.0`
- Scenario family: `component-follows-canonical-lot-route-v1` (synthetic assumption: every component follows its lot's route)
- Seed set: `operational-development@1.0.0` (`7, 19, 43, 101`)
- World / branch: `DEMO-WORLD` / `PRIMARY`
- Exporter image ID: `sha256:22b5c454525c79bd972ede94171637be94beb4c342e737dca085de673cc33a35`; ran as an unprivileged host UID with all Linux capabilities dropped and `no-new-privileges` enabled.
- Bound component operation records: 8, covering Core components `SIM-HISTORY-COMPONENT-001` and `SIM-HISTORY-COMPONENT-002` across four deterministic runs.
- Each `PROCESS_COMPLETED` component record includes exact Core product-family, lot, route, operation, resource and serialized-component IDs and revisions, Core snapshot digest, simulator run ID, independent scenario revision and event tick.
- Whole-export `core_binding_status` remains `UNBOUND` because non-operation lifecycle and dispatch records lack the full operation/resource/component closure. All component operation records are individually `BOUND`.
- No Vision observation, label, inspection result or Oracle data is included. Component history is eligible as M3 preparation input; the M3 dataset remains ineligible until Agent 2 joins authoritative Vision `InspectionObservation` records and validates its governed DatasetVersion/SplitManifest.

## Content hashes

| File | SHA-256 |
|---|---|
| `events.jsonl` | `b4ea064bd72cc2fdfc42ff6283e05ca3ccad48aefc6b8fd9394e3897eb904370` |
| `manifest.json` | `cda0982567c4f99dc502fc82597a83d30dca1c1f35a88ce47b497e11befa966a` |
| `eligibility-assessment.json` | `ef89d626e71e68d8d59a165c7a95b39e2b2f6e2a593856c1f7139a9f2059d77a` |
