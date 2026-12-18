# WP-SIM-007 versioned scenario and history export evidence

Date: 2026-12-17
Worktree: `integration/s7-dep048-sim007`
Requirements (03): FR-SIM-002, FR-SIM-003, FR-SIM-004, FR-SIM-005, FR-SIM-006, FR-SIM-007
Scope: versioned controlled synthetic scenarios and provenance-bound operational
history export. This is not model training or performance evidence.

## Implemented

- Seven immutable scenario families, version `1.0.0`: nominal, bottleneck,
  failure, maintenance, hold, excursion and rework.
- Exact `ScenarioVersion` and `SeedSet` registries; duplicate identities,
  unknown entries, duplicate seeds and invalid seeds are rejected.
- A deterministic history exporter runs the operational Simulator and uses its
  allow-listed operational events only. It writes JSONL plus a manifest with
  scenario/config/seed identities and SHA-256 lineage. Incomplete event-budget
  runs are rejected, and output files are opened exclusively to prevent
  overwriting a prior artifact.
- Export metadata is explicitly `SYNTHETIC` and declares that Oracle data is
  excluded. No serialized component identities or real-factory performance are
  asserted.

## Executed real simulator export

Command:

```text
PYTHONPATH=services/manufacturing-simulator/src:services/manufacturing-core/src:packages/contracts/src uv run --project ci --locked python -m manufacturing_simulator.history_export --scenario-id synthetic-rework --scenario-version 1.0.0 --seed-set-id operational-development --seed-set-version 1.0.0 --output-dir /tmp/cap-sim007-history-20261217
```

Result: 565 actual operational event records across seeds `7, 19, 43, 101`;
event history SHA-256 `065259f65977e2cf1f0a6ebd5b3e18674e3cdab46a1324e2be96ac51f9dc5cf9`;
provenance `SYNTHETIC`; `oracle_data_included=false`. The generated dataset is
kept outside the repository; this evidence records its identity and result.

The final time-unit-bound exporter run on the same scenario/SeedSet was written
to `/tmp/cap-sim007-history-20261217-final`: 565 event records, SHA-256
`917ab2d9923338b6c6758cb5052793ecc84fc83e6101ad440cc3bf991aa6a578`,
provenance `SYNTHETIC`, and `oracle_data_included=false`. The export manifest
records the simulator's exact `us` time unit.

The v2 exporter was also exercised on 2026-12-18 for the governed M1 consumer:

```text
PYTHONPATH=services/manufacturing-simulator/src:services/manufacturing-core/src:packages/contracts/src uv run --project ci --locked python -m manufacturing_simulator.history_export --contract-version 2 --scenario-id synthetic-rework --scenario-version 1.0.0 --seed-set-id operational-development --seed-set-version 1.0.0 --output-dir /tmp/cap-sim007-v2-m1-20261218
```

Result: 565 events, aggregate history SHA-256
`4d3193c173c43c6896e0cda82b03a5c7ba3347109afccfeee4ca4edb34737471`,
`SYNTHETIC`, with Oracle excluded. The four per-seed records carry deterministic
run IDs, world IDs, scenario revision digests, exact `us` tick ranges and per-run
history digests. Canonical Core references remain `UNBOUND`; the M1 consumer uses
only Simulator-scoped equipment history and does not infer Core identities.

Focused tests exercise all seven registered scenario versions and verify that
bottleneck/failure, maintenance, hold, excursion and rework families emit the
declared operational event kinds. They also verify deterministic export hashes,
lineage, incomplete-run rejection and no-overwrite behavior.

## Limits

This raw event-history export does not itself create a `DatasetVersion` with a
`SplitManifest` or train M1/M2/M3. Those models retain their distinct feature,
label and split contracts. M3 requires serialized-component identities and
canonical component history, which the current Simulator operational source
does not provide; no component identity is synthesized here. Model performance
is not claimed.
