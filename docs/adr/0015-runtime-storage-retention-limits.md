# ADR-0015: Runtime storage retention and quota limits

- **ADR-ID**: ADR-0015
- **Title**: Runtime storage retention and quota limits
- **Status**: ACCEPTED
- **Date**: 2026-12-13
- **DecisionOwner**: Yavuz Gümüş
- **Reviewers**: Batuhan Kaya (advisory, Temporal workflow history and artifact lifecycle consumer); Asrın Dündar (advisory, domain event retention)
- **DecisionLevel**: ADR-L2
- **AffectedCapabilities**: Observability store (ARCH-OBS-STORE); object storage (ARCH-DATA-OBJ); cache (ARCH-DATA-CACHE)
- **AffectedRequirements**: NFR-RES-006, NFR-OBS-009, NFR-RES-004
- **AffectedRisks**: PLAT-R02
- **AffectedDebt**: None
- **Supersedes**: None
- **SupersededBy**: None
- **ValidationState**: PENDING

## Context

NFR-RES-006 requires explicit retention or quota limits for logs, metrics, traces,
caches and disposable derived artifacts; NFR-OBS-009 requires at least 7 days of
integration telemetry; NFR-RES-004 requires 20% free persistent capacity before
benchmarks. 02 defers exact retention durations to Item 82, which fixes only the
7-day telemetry floor; 01 Item 69 leaves broker retention durations to be frozen
later and Item 72 states that published facts never semantically expire.
WP-OBJ-002 has to pick concrete values for the shared single-host runtime.

## Decision Drivers

- The shared host must stay inside its storage envelope without manual cleanup.
- Published domain facts, canonical state, critical artifacts and evidence must
  never be lost to an expiry rule.
- Every limit must be enforced by the runtime definition and checked in CI.

## Constraints/Assumptions

- Single Linux host, Docker Compose runtime, no new infrastructure product.
- The Event Archive does not exist yet, so the broker is the only copy of
  published events.

## Considered Options

1. Age-based expiry everywhere (including the broker).
2. Expire only disposable classes; bound canonical and critical stores by size
   quotas, headroom and refusing writes, never by deletion.
3. No explicit limits; rely on product defaults and the disk.

## Decision

Option 2, with the values recorded in `infra/retention/policy.json`:

- container logs: json-file rotation 3 × 10 MB per container;
- telemetry (logs, metrics, traces): 8 days, telemetry volume quota 4 GiB;
- JetStream: 1G file / 64M memory store, no age limit (a full store refuses publishes);
- Valkey: 192 MB, LRU, no persistence (unchanged);
- RC-D artifacts: expire after 7 days; RC-C quota 2 GiB; RC-B quota 4 GiB, never expired;
- SeaweedFS: 128 MB × 64 volumes hard cap (unchanged);
- Temporal closed workflow history: 168h;
- PostgreSQL 4 GiB, Keycloak 256 MiB, Qdrant 2 GiB quotas, never expired;
- CI artifacts: at most 90 days; shared-daemon build cache: GC keep-storage 20GB;
- evidence: retained;
- headroom: at least 20% free on the persistent filesystems.

## Rationale

8 days keeps the 7-day NFR-OBS-009 window with one day of margin for compaction
timing. 7 days for RC-D and Temporal history matches the telemetry horizon so an
incident can be reconstructed from the same week of data. Quotas are about four
to ten times the measured usage on 2026-12-13 (telemetry 66 MB, PostgreSQL
100 MB, Qdrant 420 MB), so they flag runaway growth without blocking normal use.
Option 1 would delete published facts while no Event Archive exists; option 3
violates NFR-RES-006.

## Positive Consequences

Storage growth is bounded and visible (`retention.py usage`, cap.storage.*
gauges); drift from the policy fails CI.

## Negative Consequences

A full JetStream store refuses publishes until an operator acts; quotas need
revisiting as real workloads grow.

## Risks

Quotas sized from early usage may be too small for full-scale (CHG-080)
scenarios; the usage check reports this before the disk fills.

## Operational Impact

The platform operator's `cap-retention` systemd user timer
(`tools/retention/cap-retention.{service,timer}`) runs `tools/retention/scheduled.py`
daily: `python -m cap_artifacts expire`, `retention.py usage --otlp` and
`retention.py headroom`, failing visibly on any finding or unavailable input
(`--dry-run` lists expiry candidates only). The build-cache GC is a
host-administrator setting.

## Security/Authority Impact

None: expiry uses the existing writer identity and registry lifecycle; no
authority boundary changes. Audit records are not workflow history or telemetry
and are not covered by these expiry rules (02 Audit Architecture).

## Research/Evidence Impact

Evidence and sealed benchmark records are retained; telemetry needed beyond
8 days must be sealed as evidence.

## Migration/Rollback

Values live in the Compose definitions and the policy file; rollback is a revert.
The JetStream store directory is unchanged.

## Validation Plan

CI `retention.py check`; real PostgreSQL/SeaweedFS expiry tests; INSP-OBS-RETENTION
and INSP-RES-RETENTION in the INTEGRATION environment.

## Revisit Triggers

The Event Archive lands; the full-scale CHG-080 configuration runs; any quota is
exceeded; Item 82 or Item 53 freezes different durations.

## References

infra/retention/policy.json; tools/retention/retention.py;
packages/artifacts/src/cap_artifacts/retention.py; 01 Items 69, 72, 82; 02 Observability
Architecture open decisions.
