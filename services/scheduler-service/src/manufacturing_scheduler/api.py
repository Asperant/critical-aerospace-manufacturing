"""Authenticated FastAPI candidate-generation and dispatch-facts service (CHG-152)."""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from cap_observability.health import Status
from cap_observability.telemetry import Telemetry
from cap_service_auth import (
    JwksKeySource,
    ServiceAuthError,
    ServicePrincipal,
    ServiceTokenVerifier,
    bearer_token,
)
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from manufacturing_scheduler.cpsat_problem import (
    Job,
    Machine,
    Operation,
    SchedulingProblem,
)
from manufacturing_scheduler.errors import SchedulerError
from manufacturing_scheduler.fallback import FallbackStatus, heuristic_schedule
from manufacturing_scheduler.observability import (
    CORRELATION_HEADER,
    configure_scheduler_telemetry,
    correlation,
    scheduler_health_report,
)
from manufacturing_scheduler.plans import (
    AffectedEquipment,
    AffectedMaterial,
    Assignment,
    Assumption,
    Candidate,
    Comparison,
    Computed,
    Direction,
    Generation,
    GenerationKind,
    Horizon,
    ObjectiveProfile,
    ObjectiveTerm,
    PredictedObjective,
    Rationale,
    RationaleStatus,
    RecoveryPlan,
    Solve,
    SolveStatus,
    SourceSnapshot,
    ValidationResult,
    ValidationStatus,
)
from manufacturing_scheduler.snapshot import (
    FreshnessMode,
    FreshnessPolicy,
    MaintenanceState,
    Usability,
    parse_snapshot,
)
from manufacturing_scheduler.store import (
    DispatchFactQuery,
    DispatchFactRecord,
    PostgresSchedulerStore,
    SchedulerPersistenceError,
    SchedulerStore,
    open_connection_factory,
)

LOGGER = logging.getLogger("manufacturing_scheduler")
SCHEDULER_ISSUER = "http://keycloak:8080/realms/cap-platform"
SCHEDULER_JWKS_URL = f"{SCHEDULER_ISSUER}/protocol/openid-connect/certs"
SCHEDULER_AUDIENCE = "manufacturing-scheduler"
DISPATCH_FACTS_SCOPE = "scheduler:dispatch-facts:read"
CANDIDATE_GENERATE_SCOPE = "scheduler:candidate:generate"
DISPATCH_FACTS_CONTRACT = "scheduler.dispatch-facts-query.v1"
DEFAULT_FACT_READER_CLIENTS = frozenset(
    {
        "cap-automation-policy-reader",
        "cap-core-schedule-activation-facts-reader",
    }
)
DEFAULT_GENERATOR_CLIENTS = frozenset(
    {
        "cap-scheduler-candidate-generator",
        "cap-operations-bff",
    }
)


class VerifierLike(Protocol):
    def verify(self, token: str) -> ServicePrincipal: ...


class CandidateGenerationRequest(BaseModel):
    world_id: str = Field(min_length=1)
    run_id: str = Field(min_length=1)
    branch_id: str = Field(min_length=1)
    incident_id: str = Field(min_length=1)
    recovery_plan_id: str = Field(min_length=1)
    proposal_id: str = Field(min_length=1)
    proposal_revision: str = Field(min_length=1)
    source_revision: str = Field(min_length=1)
    schedule_id: str = Field(min_length=1)
    schedule_revision: str = Field(min_length=1)
    planning_snapshot: dict[str, Any]
    duration_ticks_by_visit: dict[str, int]
    route_revisions_by_id: dict[str, str]
    operation_revisions_by_visit: dict[str, str]
    horizon_ticks: int = Field(default=600, ge=1, le=100_000)
    tick_seconds: int = Field(default=60, ge=1, le=3600)
    valid_for_seconds: int = Field(default=3600, ge=60, le=86400)


def _client_allowlist(
    environ: Mapping[str, str], env_name: str, allowed_pool: frozenset[str]
) -> frozenset[str]:
    raw = environ.get(env_name, "").strip()
    if not raw:
        return allowed_pool
    parsed = frozenset(item.strip() for item in raw.split(",") if item.strip())
    if not parsed or not parsed.issubset(allowed_pool):
        raise RuntimeError(f"Scheduler identity allowlist rejected for {env_name}")
    return parsed


def _build_verifier(
    environ: Mapping[str, str],
    *,
    allowlist_env: str,
    allowed_pool: frozenset[str],
) -> ServiceTokenVerifier:
    issuer = environ.get("CAP_SCHEDULER_AUTH_ISSUER", SCHEDULER_ISSUER).strip()
    jwks = environ.get("CAP_SCHEDULER_AUTH_JWKS_URL", SCHEDULER_JWKS_URL).strip()
    audience = environ.get("CAP_SCHEDULER_AUTH_AUDIENCE", SCHEDULER_AUDIENCE).strip()
    if issuer != SCHEDULER_ISSUER or not jwks or audience != SCHEDULER_AUDIENCE:
        raise RuntimeError("Scheduler service auth configuration rejected")
    return ServiceTokenVerifier(
        issuer=issuer,
        audience=audience,
        allowed_clients=_client_allowlist(environ, allowlist_env, allowed_pool),
        keys=JwksKeySource(jwks),
    )


def scheduler_fact_reader_verifier(
    environ: Mapping[str, str] = os.environ,
) -> ServiceTokenVerifier:
    return _build_verifier(
        environ,
        allowlist_env="CAP_SCHEDULER_FACT_READER_ALLOWED_CLIENTS",
        allowed_pool=DEFAULT_FACT_READER_CLIENTS,
    )


def scheduler_generator_verifier(
    environ: Mapping[str, str] = os.environ,
) -> ServiceTokenVerifier:
    return _build_verifier(
        environ,
        allowlist_env="CAP_SCHEDULER_GENERATOR_ALLOWED_CLIENTS",
        allowed_pool=DEFAULT_GENERATOR_CLIENTS,
    )


def _authenticate(
    request: Request,
    verifier: VerifierLike,
    *,
    required_scope: str,
    allowed_clients: frozenset[str],
) -> ServicePrincipal:
    try:
        principal = verifier.verify(bearer_token(request.headers.get("authorization")))
        verifier_clients = getattr(verifier, "_allowed", None)
        effective_clients = (
            frozenset(verifier_clients)
            if verifier_clients is not None
            else allowed_clients
        )
        if (
            principal.client_id not in effective_clients
            or principal.client_id not in allowed_clients
            or principal.audience != SCHEDULER_AUDIENCE
        ):
            raise ServiceAuthError("CLIENT_NOT_ALLOWED")
        principal.require_exact_scopes(frozenset({required_scope}))
        return principal
    except ServiceAuthError as exc:
        status = 503 if exc.code == "SIGNING_KEYS_UNAVAILABLE" else 401
        raise HTTPException(
            status_code=status,
            detail="authenticated Scheduler service client required",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def generate_and_persist_candidate(
    request: CandidateGenerationRequest,
    *,
    store: SchedulerStore,
    now: datetime,
) -> tuple[RecoveryPlan, tuple[DispatchFactRecord, ...]]:
    """Generate a candidate RecoveryPlan (Validation NOT_RUN) and persist facts."""
    normalized_now = now.astimezone(UTC).replace(microsecond=0)
    snapshot = parse_snapshot(
        request.planning_snapshot,
        expected_world_id=request.world_id,
        policy=FreshnessPolicy(now=normalized_now, mode=FreshnessMode.NORMAL),
    )
    if snapshot.world_id != request.world_id:
        raise ValueError(
            f"snapshot world_id {snapshot.world_id!r} != request {request.world_id!r}"
        )
    if snapshot.usability is not Usability.NORMAL:
        raise ValueError(
            f"snapshot usability is {snapshot.usability.value}, expected NORMAL"
        )

    available_machines = tuple(
        Machine(machine_id=eq.equipment_id, capacity=1, unavailable=())
        for eq in snapshot.equipment
        if eq.maintenance_state is MaintenanceState.AVAILABLE
    )
    if not available_machines:
        raise ValueError("no AVAILABLE equipment present in PlanningSnapshot")
    equipment_revs = {eq.equipment_id: eq.revision for eq in snapshot.equipment}

    jobs: list[Job] = []
    lot_by_id = {lot.lot_id: lot for lot in snapshot.lots}
    for lot in snapshot.lots:
        visit_id = lot.visit.visit_id
        duration = request.duration_ticks_by_visit.get(visit_id)
        if duration is None or isinstance(duration, bool) or duration < 1:
            raise ValueError(
                f"explicit positive duration_ticks required for visit {visit_id!r}"
            )
        if lot.visit.route_id not in request.route_revisions_by_id:
            raise ValueError(
                f"explicit route_revision required for route {lot.visit.route_id!r}"
            )
        if visit_id not in request.operation_revisions_by_visit:
            raise ValueError(
                f"explicit operation_revision required for visit {visit_id!r}"
            )
        jobs.append(
            Job(
                job_id=lot.lot_id,
                operations=(
                    Operation(
                        operation_id=visit_id,
                        duration_ticks=duration,
                        eligible_machine_ids=lot.eligible_equipment_ids,
                    ),
                ),
                release_tick=0,
                due_tick=max(
                    1,
                    min(
                        request.horizon_ticks,
                        int(
                            (lot.due_at - normalized_now).total_seconds()
                            // request.tick_seconds
                        ),
                    ),
                ),
                held=False,
            )
        )

    problem = SchedulingProblem(
        tick_unit="minute",
        horizon_ticks=request.horizon_ticks,
        machines=available_machines,
        jobs=tuple(jobs),
    )
    fallback_result = heuristic_schedule(problem)
    if fallback_result.status is not FallbackStatus.CANDIDATE:
        raise ValueError(
            f"candidate solver produced {fallback_result.status.value}: {fallback_result.reason}"
        )

    valid_until = min(
        snapshot.valid_until.astimezone(UTC).replace(microsecond=0),
        normalized_now + timedelta(seconds=request.valid_for_seconds),
    )
    if valid_until <= normalized_now:
        raise ValueError("candidate plan validity window has already expired")

    assignments: list[Assignment] = []
    max_end_tick = 1
    for idx, placement in enumerate(fallback_result.placements, start=1):
        lot = lot_by_id[placement.job_id]
        max_end_tick = max(max_end_tick, placement.end_tick)
        assignments.append(
            Assignment(
                assignment_id=f"asgn-{idx:03d}",
                lot_id=lot.lot_id,
                lot_revision=lot.revision,
                route_id=lot.visit.route_id,
                visit_id=placement.operation_id,
                equipment_id=placement.machine_id,
                equipment_revision=equipment_revs[placement.machine_id],
                start_at=normalized_now
                + timedelta(seconds=placement.start_tick * request.tick_seconds),
                end_at=normalized_now
                + timedelta(seconds=placement.end_tick * request.tick_seconds),
            )
        )

    candidate_id = "cand-fifo-earliest-001"
    candidate = Candidate(
        candidate_id=candidate_id,
        algorithm_id="fifo-earliest-feasible",
        algorithm_version="1.0.0",
        horizon=Horizon(
            start_at=normalized_now,
            end_at=normalized_now
            + timedelta(seconds=max_end_tick * request.tick_seconds),
        ),
        assignments=tuple(assignments),
        predicted_objectives=(
            PredictedObjective(
                metric="makespan",
                unit="seconds",
                status=Computed.COMPUTED,
                value=float(max_end_tick * request.tick_seconds),
            ),
        ),
        solve=Solve(status=SolveStatus.FEASIBLE, wall_time_ms=1.0),
        validation_result=ValidationResult(status=ValidationStatus.NOT_RUN),
    )

    plan = RecoveryPlan(
        recovery_plan_id=request.recovery_plan_id,
        incident_id=request.incident_id,
        world_id=request.world_id,
        source_snapshot=SourceSnapshot(
            snapshot_revision=snapshot.snapshot_revision,
            generated_at=snapshot.generated_at.astimezone(UTC).replace(microsecond=0),
        ),
        base_schedule_version=snapshot.current_schedule_version,
        generated_at=normalized_now,
        valid_until=valid_until,
        generation=Generation(
            kind=GenerationKind.GENERATOR_OUTPUT,
            generator_id="manufacturing-scheduler",
            generator_version="0.1.0",
        ),
        affected_material=tuple(
            AffectedMaterial(
                lot_id=lot.lot_id,
                lot_revision=lot.revision,
                route_id=lot.visit.route_id,
                visit_id=lot.visit.visit_id,
                position=lot.visit.position,
            )
            for lot in snapshot.lots
        ),
        affected_equipment=tuple(
            AffectedEquipment(
                equipment_id=eq.equipment_id,
                equipment_revision=eq.revision,
            )
            for eq in snapshot.equipment
        ),
        assumptions=(
            Assumption(
                assumption_id="asm-candidate-only-01",
                statement="Candidate plan is not validated and does not activate any Core schedule.",
            ),
        ),
        objective_profile=ObjectiveProfile(
            profile_id="recovery-default",
            profile_version="1.0.0",
            method="LEXICOGRAPHIC_WEIGHTED",
            terms=(
                ObjectiveTerm(
                    metric="makespan",
                    unit="seconds",
                    direction=Direction.MINIMIZE,
                    weight=1.0,
                ),
            ),
        ),
        candidate_schedules=(candidate,),
        recommended_candidate_id=candidate_id,
        comparison=Comparison(status=Computed.COMPUTED, ranking=(candidate_id,)),
        rationale=Rationale(
            status=RationaleStatus.TRACE_DERIVED,
            summary="Deterministic FIFO earliest-feasible candidate schedule.",
            trace_refs=(snapshot.snapshot_revision,),
        ),
    )
    wire_payload = plan.to_wire()
    # Validate round-trip strict contract before persistence
    RecoveryPlan.from_wire(wire_payload)
    plan_digest = plan.content_digest

    facts = tuple(
        DispatchFactRecord(
            schedule_id=request.schedule_id,
            schedule_revision=request.schedule_revision,
            proposal_id=request.proposal_id,
            proposal_revision=request.proposal_revision,
            plan_id=plan.recovery_plan_id,
            plan_digest=plan_digest,
            world_id=request.world_id,
            run_id=request.run_id,
            branch_id=request.branch_id,
            source_revision=request.source_revision,
            lot_id=assignment.lot_id,
            lot_revision=assignment.lot_revision,
            route_id=assignment.route_id,
            route_revision=request.route_revisions_by_id[assignment.route_id],
            operation_id=assignment.visit_id,
            operation_revision=request.operation_revisions_by_visit[
                assignment.visit_id
            ],
            resource_id=assignment.equipment_id,
            producer_id="manufacturing-scheduler",
            generated_at=normalized_now,
            valid_until=valid_until,
        )
        for assignment in assignments
    )
    store.save_candidate(
        world_id=request.world_id,
        run_id=request.run_id,
        branch_id=request.branch_id,
        plan_id=plan.recovery_plan_id,
        plan_digest=plan_digest,
        incident_id=request.incident_id,
        source_snapshot_revision=snapshot.snapshot_revision,
        source_revision=request.source_revision,
        recommended_candidate_id=candidate_id,
        generated_at=normalized_now,
        valid_until=valid_until,
        plan_wire=wire_payload,
        dispatch_facts=facts,
    )
    return plan, facts


def create_scheduler_app(
    store: SchedulerStore,
    *,
    fact_reader_verifier: VerifierLike,
    generator_verifier: VerifierLike | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    telemetry: Telemetry | None = None,
    database_probe: Callable[[], None] | None = None,
) -> FastAPI:
    """``/health/ready`` exists only with both ``telemetry`` and ``database_probe``.

    The app owns ``telemetry`` and shuts it down when its lifespan ends.
    """

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            if telemetry is not None:
                telemetry.shutdown()

    app = FastAPI(
        title="Manufacturing Scheduler API",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    effective_generator_verifier = generator_verifier or fact_reader_verifier

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:  # pyright: ignore[reportUnusedFunction]
        return {
            "status": "ok",
            "service": "manufacturing-scheduler",
            "contract": DISPATCH_FACTS_CONTRACT,
        }

    if telemetry is not None and database_probe is not None:
        environment = telemetry.resource["deployment.environment.name"]

        @app.get("/health/ready", include_in_schema=False)
        def ready(request: Request) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
            try:
                correlation_id = correlation(request.headers.get(CORRELATION_HEADER))
            except ValueError:
                correlation_id = correlation()
            database: Status = "READY"
            try:
                database_probe()
            except Exception:
                database = "UNAVAILABLE"
                # No exception text: a driver error can carry the DSN.
                LOGGER.warning(
                    "Scheduler readiness check failed",
                    extra={
                        "event_name": "scheduler.readiness_failed",
                        "correlation_id": correlation_id,
                        "error_code": "SCHEDULER_STORE_UNAVAILABLE",
                    },
                )
            report = scheduler_health_report(
                environment=environment,
                # This runtime reads no Twin: snapshots arrive in the request body.
                twin_snapshot_status=None,
                database_status=database,
                correlation_id=correlation_id,
            )
            return JSONResponse(
                report,
                status_code=503 if report["status"] == "UNAVAILABLE" else 200,
                headers={
                    "Cache-Control": "no-store",
                    CORRELATION_HEADER: correlation_id,
                },
            )

    @app.get(
        "/internal/v1/dispatch-facts",
        operation_id="schedulerDispatchFactsQueryV1",
    )
    def get_dispatch_facts(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        world_id: str = Query(min_length=1),
        environment_id: str = Query(min_length=1),
        proposal_id: str = Query(min_length=1),
        proposal_revision: str = Query(min_length=1),
        plan_id: str = Query(min_length=1),
        plan_digest: str = Query(min_length=1),
        lot_id: str = Query(min_length=1),
    ) -> dict[str, Any]:
        _authenticate(
            request,
            fact_reader_verifier,
            required_scope=DISPATCH_FACTS_SCOPE,
            allowed_clients=DEFAULT_FACT_READER_CLIENTS,
        )
        query = DispatchFactQuery(
            world_id=world_id,
            environment_id=environment_id,
            proposal_id=proposal_id,
            proposal_revision=proposal_revision,
            plan_id=plan_id,
            plan_digest=plan_digest,
            lot_id=lot_id,
        )
        try:
            record = store.read_dispatch_facts(query)
        except SchedulerPersistenceError as exc:
            status_code = 404 if exc.code == "DISPATCH_FACTS_NOT_FOUND" else 409
            raise HTTPException(status_code=status_code, detail=exc.code) from exc
        return {
            "contract_version": DISPATCH_FACTS_CONTRACT,
            "query_binding": {
                "world_id": world_id,
                "environment_id": environment_id,
                "proposal_id": proposal_id,
                "proposal_revision": proposal_revision,
                "plan_id": plan_id,
                "plan_digest": plan_digest,
                "lot_id": lot_id,
            },
            "facts": record.to_wire(),
        }

    @app.post(
        "/internal/v1/recovery-plans",
        status_code=201,
        operation_id="schedulerCandidateGenerateV1",
    )
    def post_recovery_plan(  # pyright: ignore[reportUnusedFunction]
        body: CandidateGenerationRequest,
        request: Request,
    ) -> dict[str, Any]:
        _authenticate(
            request,
            effective_generator_verifier,
            required_scope=CANDIDATE_GENERATE_SCOPE,
            allowed_clients=DEFAULT_GENERATOR_CLIENTS,
        )
        try:
            plan, facts = generate_and_persist_candidate(body, store=store, now=clock())
        except (SchedulerError, ValueError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except SchedulerPersistenceError as exc:
            raise HTTPException(status_code=409, detail=exc.code) from exc
        return {
            "contract": "scheduler.recovery-plan.v1",
            "authority": "CANDIDATE_ONLY",
            "world_id": body.world_id,
            "run_id": body.run_id,
            "branch_id": body.branch_id,
            "plan_id": plan.recovery_plan_id,
            "plan_digest": plan.content_digest,
            "dispatch_fact_count": len(facts),
            "recovery_plan": plan.to_wire(),
        }

    @app.get(
        "/internal/v1/recovery-plans/{plan_id}",
        operation_id="schedulerRecoveryPlanQueryV1",
    )
    def get_recovery_plan(  # pyright: ignore[reportUnusedFunction]
        plan_id: str,
        request: Request,
        world_id: str = Query(min_length=1),
        run_id: str = Query(min_length=1),
        branch_id: str = Query(min_length=1),
    ) -> dict[str, Any]:
        _authenticate(
            request,
            fact_reader_verifier,
            required_scope=DISPATCH_FACTS_SCOPE,
            allowed_clients=DEFAULT_FACT_READER_CLIENTS,
        )
        try:
            return store.read_recovery_plan(
                world_id=world_id,
                run_id=run_id,
                branch_id=branch_id,
                plan_id=plan_id,
            )
        except SchedulerPersistenceError as exc:
            raise HTTPException(status_code=404, detail=exc.code) from exc

    @app.get(
        "/internal/v1/recovery-plans",
        operation_id="schedulerRecoveryPlanListV1",
    )
    def list_recovery_plans(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        world_id: str = Query(min_length=1),
        run_id: str = Query(min_length=1),
        branch_id: str = Query(min_length=1),
        limit: int = Query(default=10, ge=1, le=50),
    ) -> dict[str, Any]:
        _authenticate(
            request,
            fact_reader_verifier,
            required_scope=DISPATCH_FACTS_SCOPE,
            allowed_clients=DEFAULT_FACT_READER_CLIENTS,
        )
        items = store.list_recovery_plans(
            world_id=world_id,
            run_id=run_id,
            branch_id=branch_id,
            limit=limit,
        )
        return {"items": items}

    return app


def create_app_from_env(environ: Mapping[str, str] = os.environ) -> FastAPI:
    dsn = environ.get("CAP_SCHEDULER_DSN", "").strip()
    if not dsn:
        raise RuntimeError("CAP_SCHEDULER_DSN is required")

    connect = open_connection_factory(dsn)
    store = PostgresSchedulerStore(connect)
    fact_reader_verifier = scheduler_fact_reader_verifier(environ)
    generator_verifier = scheduler_generator_verifier(environ)

    def database_probe() -> None:
        # Reads no row; fails without the database, the schema or the read grant.
        with connect() as conn:
            conn.execute("SELECT 1 FROM scheduler.candidate_recovery_plan LIMIT 0")

    return create_scheduler_app(
        store,
        fact_reader_verifier=fact_reader_verifier,
        generator_verifier=generator_verifier,
        telemetry=configure_scheduler_telemetry(environ=environ),
        database_probe=database_probe,
    )
