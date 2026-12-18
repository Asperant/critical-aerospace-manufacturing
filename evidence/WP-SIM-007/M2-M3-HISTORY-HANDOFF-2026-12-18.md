# M2/M3 Simulator history handoff

Date: 2026-12-18
WP: WP-SIM-007
Main revision: `b50a6bf856ebc376ed081f3410550d707945ed57`
Change controls: CHG-092 (v3 history evolution), CHG-094 (read-only Core identity query)

## Published integration artifacts

- `packages/contracts/registry/core.simulator-identity-snapshot.v1.json` and
  `services/manufacturing-core/contracts/v1/simulator-identity-snapshot.v1.schema.json`:
  authenticated, read-only Core identity snapshot. The exact service grant is
  `cap-simulator-history` / `core:simulator-identity:read`; it authorizes only
  `core.simulator-identity-snapshot.v1`.
- `packages/contracts/registry/simulator.operational-history-export.v3.json` and
  `services/manufacturing-simulator/contracts/v3/operational-history-export.v3.schema.json`:
  additive v3 history artifact. v1 and v2 remain unchanged.
- `tools/demo-runtime/src/cap_demo_runtime/core_history_export.py` and
  `tools/demo-runtime/src/cap_demo_runtime/core_history_export_cli.py`: authenticated
  Core query adapter and Simulator-side v3 exporter. The CLI writes an immutable
  manifest and JSONL event stream with exclusive creation.
- `evidence/WP-SIM-007/CHG-092-V3-IMPLEMENTATION-2026-12-18.md`: implementation,
  test and acceptance-boundary record.

The exact query and exporter implementation merged through #489 and #490;
service identity and scope were configured through #488.

## Dataset eligibility as of this revision

| Dataset | Status | Evidence required before eligibility |
|---|---|---|
| M2 | NOT ELIGIBLE | A real v3 export with canonical product-family and route references bound by exact identity/revision to Core snapshots, plus preserved scenario, seed, world, run, branch and temporal provenance. No live Core-bound export is published yet. |
| M3 | NOT ELIGIBLE | M2 bindings plus Simulator events carrying canonical serialized-component IDs, authoritative Core component references, and component-level operation history. Vision observations must join by exact canonical component identity and observation provenance. No such real joined export is published. |

The v3 binder leaves absent or unmatched identity references `UNBOUND`/`null`;
lot-level events do not acquire component identities by inference. Vision remains
the producer of inspection observations. Simulator and Core revisions are recorded
independently; content digests are not correspondence, freshness or signature proof.
Oracle-only data is excluded.

The live acceptance stack available during this handoff runs an older Simulator
image without `core_history_export_cli`; therefore it did not produce runtime
acceptance evidence for this revision. Contract and unit tests do not establish a
dataset or training eligibility. Agent 2 may consume the published schemas and
adapter, but must keep M2/M3 preparation blocked until the evidence above is produced
from a current authenticated integration run.
