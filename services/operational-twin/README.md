# Operational Twin

This service is a read-only projection of canonical manufacturing events. It
does not own manufacturing transitions and has no mutation command surface.

## Local slice

The projection core keeps an explicit `(world_id, branch_id)` scope, an
aggregate revision map, an applied-event ledger, and a source-event revision.
Duplicate delivery is idempotent. Old events are rejected, revision gaps mark
the projection `STALE` and require reconciliation, and world/branch mismatch is
rejected before any local effect.

Projected entities expose an explicit epistemic class (`ACTUAL`, `OBSERVED`,
`INFERRED`, `PREDICTED`, `PLANNED` or `COUNTERFACTUAL`) and query freshness.
Recoverable dependency lag is marked `DEGRADED`; revision gaps remain
fail-closed `STALE`. Unknown epistemic values are rejected before projection
state changes.

`migrations/0001_twin.sql` defines the `twin` read model, applied-event and
unresolved-gap ledgers, and projection revision tables. `PostgresProjectionStore`
restores and advances that model using the caller-owned transaction, so
projection state and the EVT-003 delivery ledger commit before ACK. A detected
sequence gap rolls back and NAKs the delivery, then records `STALE` in a
separate transaction without claiming the rejected event as applied. Markers
survive restart, and unrelated aggregate updates cannot clear them. The world
returns to `FRESH` only after all marked revisions are accepted. Deployment
applies this migration and supplies a schema-scoped runtime connection.

## Runtime boundary

`nats_consumer.py` reuses the EVT-002 envelope validator and binds the EVT-003
consumer to `PostgresProjectionStore` in the same caller-owned transaction.
Stream, subject, durable and ACK settings remain explicit inputs; this package
does not provision or alter NATS durables. The demo Twin worker observes broker
disconnects and JetStream pending/unacknowledged deliveries. It persists
recoverable lag as `DEGRADED`, keeps known sequence gaps `STALE`, and clears a
degraded status only after the connection is available and the durable backlog
is drained. The real Core outbox → PostgreSQL → JetStream → Twin acceptance
exercises a two-event backlog and verifies the status stays degraded until both
events are projected. This does not measure the separate five-minute outage and
15-minute drain target in NFR-REL-006. When the OTLP endpoint is configured, the
worker exports `twin_event_lag` as pending plus unacknowledged JetStream events.

## Recovery

On a revision gap the projector becomes `STALE`; operators must reconcile or
rebuild from canonical sources before current-state semantics are restored.
Startup catch-up is deterministic through `Projector.catch_up`. A process
restart must retain the applied-event ledger and source revision in the runtime
database; the migration is intentionally not destructive.

### Authenticated retained-history rebuild — CHG-133 / WP-TWIN-004

`twin-rebuild` uses the exact `cap-twin` client-credentials grant
`core:event-history:read` at the `manufacturing-core` audience. It pages the
Core-owned retained outbox through `core.event-history.v1`; Twin receives no
Core database credential. Each replay is bound to an explicit world, run and
branch. Original event envelopes are passed to the existing projector without
rewriting event identity or provenance.

Run inside the supported demo runtime container, with the normal `demo-twin.env`
service credentials loaded:

```text
twin-rebuild --mode full --world-id DEMO-WORLD \
  --simulation-run-id <current-run-id> --branch-id PRIMARY
```

The command holds the exact Twin projection advisory lock so live delivery cannot
interleave with historical replay. The persisted projection remains `STALE` and
must not be served as current until every page through the fixed Core replay
boundary has been applied and the no-gap check passes. If a full replay stops
after a durable page prefix, use `--mode partial` to resume after the persisted
Core event identity. Partial catch-up rejects unresolved projection gaps; use a
full replay to reconstruct a gapped projection. An interrupted/failed command
leaves the projection stale. It does not call Automation or any live side-effect
consumer.

AV-SCEN-08 exercises both modes in sequence inside the same isolated supported
runtime. Supply the exact world, run and branch selected for the recovery drill:

```text
bash /app/tools/demo-runtime/scripts/av_scen_08.sh DEMO-WORLD <current-run-id> PRIMARY
```

The script prints one JSON report for the full rebuild and one for partial
catch-up. Keep both reports with the run's ordinary evidence record; neither
report by itself certifies the benchmark-scale recovery target.

```text
twin-rebuild --mode partial --world-id DEMO-WORLD \
  --simulation-run-id <current-run-id> --branch-id PRIMARY
```

The printed JSON reports mode, exact scope, events seen/applied, checkpoint,
final event identity and elapsed time. AV-SCEN-08 and benchmark-scale NFR-REC-008
recovery duration still require the supported runtime and retained benchmark
dataset; component tests do not establish those acceptance results.

## SchedulingSnapshot query

`TwinQueryAPI.get_scheduling_snapshot_v1` exposes the read-only, versioned
`core.scheduling-snapshot.v1` contract for approved consumer scopes. It validates
the explicit world, exact field set, UTC timestamps and freshness window, then
returns a defensive copy. The caller supplies the provider that reads the
current projection; this package does not define an HTTP route or infer missing
projection data.

The API records `twin.scheduling_snapshot.query.duration` in seconds with only
bounded `operation` and `outcome` attributes. It omits world and consumer IDs.
This measures the Twin method, not the backend/BFF receipt-to-response NFR; the
formal BENCH-PERF-CORE measurement remains unexecuted.

## Effect verification view — WP-TWIN-006

`EffectVerificationAPI` is a read-only query over a caller-supplied Core event
and the current Twin projection. The caller must pass the event only after
validating it at the Core/event boundary, and must provide the explicit branch
scope. It binds the observation to the event's Core `causation_id` and returns
that command identity with the outcome and aggregate revision. Dispatch effects
also require the projected dispatch identity to match the event's command
causation. The query requires the `twin:effect-verification:read` scope and
never reads or mutates Core.

The current predicates cover Core `production.lot-held` v1/v2 and
`production.lot-dispatch-authorized` v1, matching the fields already projected
by `Projector`. The PostgreSQL read checks projection freshness, the exact
consumer-scoped applied-event identity, aggregate revision, source event/revision
and the action's projected fields. A later aggregate revision verifies only when
the event ledger records the exact event and the current projection still retains
its expected effect fields. Stale/degraded projections, mismatches, unsupported
events and unavailable reads never return `VERIFIED`.

`verify_run` produces one result per unique Core event; `assert_run_converged`
fails if any result is unresolved. Unsupported actions, including hold release
which currently emits no Core event in this implementation, remain unresolved.
This view does not provide an HTTP route, authenticate the event or caller,
implement a durable Automation workflow, or establish AV-SCEN-01,
BENCH-E2E-001, DEMO-GS01-001 or the NFR-REL-010 evaluation measurement.
