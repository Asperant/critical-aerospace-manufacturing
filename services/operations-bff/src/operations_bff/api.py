"""FastAPI transport adapter: HTTP only, no authentication logic of its own.

Wires getSession and logout from the v1 contract onto the session primitives,
and startLogin and completeLogin when a LoginService is supplied.
Queries and commands are not wired.
"""

from __future__ import annotations

import os
import re
import time
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Annotated

from cap_observability.propagation import server_span
from fastapi import Depends, FastAPI, Path, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.types import Lifespan

from .actor import (
    Authenticated,
    authenticate_request,
    derive_actor_context,
    reject_browser_authority,
)
from .approval_center import ApprovalCenterService, ApprovalDecision, ApprovalQuery
from .bounded_auth import MARKER_HEADER, BoundedTestAuth
from .config import COOKIE_NAME, LOGIN_COOKIE_NAME, CookieSettings
from .diagnostics import DiagnosticsService
from .errors import BadRequest, BffError, Unavailable
from .facility_state import FacilityStateQuery, FacilityStateService
from .incident_timeline import IncidentTimelineQuery, IncidentTimelineService
from .inspection import InspectionReader
from .login import LoginService
from .observability import (
    CORRELATION_HEADER,
    access_record,
    health_body,
    health_environment,
    log_access,
    new_correlation_id,
)
from .overview import OverviewQuery, OverviewService
from .session import SessionManager, SessionRecord, session_view

Param = Annotated[str, Query(min_length=1, max_length=2048, pattern=r"\S")]
Ident = Annotated[str, Query(min_length=1, max_length=256, pattern=r"\S")]
OptIdent = Annotated[str | None, Query(min_length=1, max_length=256, pattern=r"\S")]
AsOf = Annotated[
    str | None,
    Query(
        pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?Z$"
    ),
]
Limit = Annotated[int, Query(ge=1, le=100)]
CursorParam = Annotated[str | None, Query(min_length=1, max_length=512, pattern=r"\S")]
ApprovalId = Annotated[str, Path(min_length=1, max_length=256, pattern=r"\S")]


def require_session(request: Request) -> Authenticated:
    """Dependency: runs before query validation, so anonymous callers get 401."""
    state = request.app.state
    return authenticate_request(
        state.sessions,
        method=request.method,
        cookies=request.cookies,
        headers=request.headers,
        now=state.clock(),
    )


Session = Annotated[Authenticated, Depends(require_session)]


def utc_now() -> datetime:
    return datetime.now(UTC)


def secure_cookies() -> bool:
    """HTTP cookies are disabled only by an explicit local demo setting."""
    return os.environ.get("OPERATIONS_BFF_COOKIE_SECURE", "1") != "0"


def correlation_id_of(request: Request) -> str:
    """The id the access middleware assigned to this request."""
    value = getattr(request.state, "correlation_id", None)
    return value if isinstance(value, str) else new_correlation_id()


def error_response(exc: BffError, correlation_id: str) -> JSONResponse:
    return JSONResponse(
        exc.envelope(correlation_id=correlation_id), status_code=exc.status
    )


def write_session_cookie(
    response: Response, record: SessionRecord, cookie: CookieSettings, now: datetime
) -> None:
    """Set the opaque session cookie; lifetime is the session's remaining life."""
    remaining = max(0, int((record.expires_at - now).total_seconds()))
    response.set_cookie(
        key=COOKIE_NAME,
        value=record.session_id,
        max_age=remaining,
        path="/",
        secure=secure_cookies(),
        httponly=True,
        samesite=cookie.same_site,
    )


def clear_session_cookie(response: Response, cookie: CookieSettings) -> None:
    response.delete_cookie(
        key=COOKIE_NAME,
        path="/",
        secure=secure_cookies(),
        httponly=True,
        samesite=cookie.same_site,
    )


def create_app(
    manager: SessionManager,
    *,
    cookie: CookieSettings,
    clock: Callable[[], datetime] = utc_now,
    login: LoginService | None = None,
    post_login_redirect: str = "/",
    lifespan: Lifespan[FastAPI] | None = None,
    inspections: InspectionReader | None = None,
    overview: OverviewService | None = None,
    facility_state: FacilityStateService | None = None,
    approval_center: ApprovalCenterService | None = None,
    incident_timeline: IncidentTimelineService | None = None,
    health_environment_id: str | None = None,
    test_auth: BoundedTestAuth | None = None,
    diagnostics: DiagnosticsService | None = None,
) -> FastAPI:
    if not post_login_redirect.startswith("/") or post_login_redirect.startswith("//"):
        raise ValueError("post_login_redirect must be a same-origin absolute path")
    # The contract file is the only API description; no generated docs surface.
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    app.state.sessions = manager
    app.state.clock = clock
    environment_id = health_environment_id or health_environment()

    @app.middleware("http")
    async def observe(  # pyright: ignore[reportUnusedFunction]
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        correlation_id = new_correlation_id()
        request.state.correlation_id = correlation_id
        started = time.perf_counter()
        status = 500
        # WP-OBS-002: the browser edge starts its own trace; a browser-supplied
        # traceparent is never trusted. Backend calls carry this trace onward.
        with server_span(f"HTTP {request.method}", None) as span:
            try:
                response = await call_next(request)
                status = response.status_code
                response.headers[CORRELATION_HEADER] = correlation_id
                if test_auth is not None:  # never invisible (01 Item 52 #88, #90)
                    response.headers[MARKER_HEADER] = "ENABLED"
                return response
            finally:
                route = request.scope.get("route")
                span.update_name(
                    f"{request.method} {getattr(route, 'path', None) or 'unmatched'}"
                )
                span.set_attribute("http.response.status_code", status)
                log_access(
                    access_record(
                        method=request.method,
                        route=getattr(route, "path", None) or "unmatched",
                        operation_id=getattr(route, "operation_id", None),
                        status=status,
                        duration_ms=(time.perf_counter() - started) * 1000,
                        correlation_id=correlation_id,
                    )
                )

    @app.exception_handler(BffError)
    def bff_error(request: Request, exc: BffError) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        return error_response(exc, correlation_id_of(request))

    @app.exception_handler(RequestValidationError)
    def invalid_request(request: Request, __: RequestValidationError) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        # Never echo the rejected input back.
        return error_response(
            BadRequest("Request does not match the contract"),
            correlation_id_of(request),
        )

    @app.get("/healthz")
    def healthz(request: Request) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        # Operational surface, not part of the browser contract.
        return JSONResponse(
            health_body(
                environment=environment_id,
                login=login is not None,
                overview=overview is not None,
                facility_state=facility_state is not None,
                approval_center=approval_center is not None,
                incident_timeline=incident_timeline is not None,
                diagnostics=diagnostics is not None,
                correlation_id=correlation_id_of(request),
                test_auth=test_auth,
            ),
            headers={"Cache-Control": "no-store"},
        )

    def authenticate(request: Request) -> Authenticated:
        return authenticate_request(
            manager,
            method=request.method,
            cookies=request.cookies,
            headers=request.headers,
            now=clock(),
        )

    @app.get("/v1/session", operation_id="getSession")
    def get_session(request: Request) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        auth = authenticate(request)
        return JSONResponse(
            session_view(auth.session), headers={"Cache-Control": "no-store"}
        )

    @app.post("/v1/session/logout", operation_id="logout", status_code=204)
    def logout(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        auth = authenticate(request)
        manager.invalidate(auth.session.session_id)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        clear_session_cookie(response, cookie)
        return response

    if login is not None:
        _add_login_routes(app, login, cookie, clock, post_login_redirect)
    if inspections is not None:
        _add_inspection_routes(app, inspections)
    if overview is not None:
        _add_overview_route(app, overview, clock)
    if facility_state is not None:
        _add_facility_state_route(app, facility_state, clock)
    if approval_center is not None:
        _add_approval_center_routes(app, approval_center, clock)
    _add_incident_timeline_route(app, manager, incident_timeline, clock)
    if diagnostics is not None:
        _add_diagnostics_route(app, diagnostics)
    return app


def _add_incident_timeline_route(
    app: FastAPI,
    sessions: SessionManager,
    service: IncidentTimelineService | None,
    clock: Callable[[], datetime],
) -> None:
    @app.get("/v1/incidents/timeline", operation_id="getIncidentTimeline")
    def get_incident_timeline(
        request: Request,
        world_id: Annotated[str, Query(min_length=1, max_length=128, pattern=r"\S")],
        correlation_id: Annotated[
            str, Query(min_length=1, max_length=256, pattern=r"\S")
        ],
    ) -> JSONResponse:
        authenticate_request(
            sessions,
            method="GET",
            cookies=request.cookies,
            headers=request.headers,
            now=clock(),
        )
        request_correlation_id = getattr(request.state, "correlation_id", None)
        if not isinstance(request_correlation_id, str) or not request_correlation_id:
            raise Unavailable("BFF correlation context is unavailable")
        if service is None:
            raise Unavailable("Automation history integration is unavailable")
        result = service.get(
            IncidentTimelineQuery(
                world_id=world_id,
                correlation_id=correlation_id,
                request_correlation_id=request_correlation_id,
            ),
            generated_at=clock(),
        )
        return JSONResponse(result, headers={"Cache-Control": "no-store"})


def _add_approval_center_routes(
    app: FastAPI, approvals: ApprovalCenterService, clock: Callable[[], datetime]
) -> None:
    @app.get("/v1/approvals", operation_id="listApprovals")
    def list_approvals(
        request: Request,
        auth: Session,
        status: Annotated[str, Query(pattern="^(PENDING|COMPLETED|ALL)$")] = "PENDING",
        limit: Limit = 50,
        cursor: CursorParam = None,
    ) -> JSONResponse:
        query = ApprovalQuery(
            status=status,
            limit=limit,
            cursor=cursor,
            actor=derive_actor_context(auth.session, None),
            authenticated=auth,
            correlation_id=correlation_id_of(request),
        )
        return JSONResponse(
            approvals.list(query), headers={"Cache-Control": "no-store"}
        )

    @app.get("/v1/approvals/{approval_request_id}", operation_id="getApproval")
    def get_approval(
        approval_request_id: ApprovalId,
        request: Request,
        auth: Session,
    ) -> JSONResponse:
        query = ApprovalQuery(
            status="ALL",
            limit=1,
            cursor=None,
            actor=derive_actor_context(auth.session, None),
            authenticated=auth,
            correlation_id=correlation_id_of(request),
        )
        return JSONResponse(
            approvals.detail(approval_request_id, query),
            headers={"Cache-Control": "no-store"},
        )

    @app.post(
        "/v1/approvals/{approval_request_id}/decision", operation_id="decideApproval"
    )
    async def decide_approval(
        approval_request_id: ApprovalId,
        request: Request,
        auth: Session,
    ) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception:
            raise BadRequest("Request body must be JSON") from None
        if not isinstance(payload, dict):
            raise BadRequest("Request body must be an object")
        reject_browser_authority(payload)
        if set(payload) != {
            "contract_version",
            "decision",
            "request_revision",
            "binding_sha256",
            "expected_revision",
            "policy_version",
            "idempotency_key",
            "reason",
        }:
            raise BadRequest("Decision request fields are missing or unknown")
        if payload["contract_version"] != "bff.approval-decision.v1":
            raise BadRequest("Unsupported decision contract version")
        if (
            not isinstance(payload["request_revision"], int)
            or isinstance(payload["request_revision"], bool)
            or payload["request_revision"] != 1
            or not isinstance(payload["binding_sha256"], str)
            or re.fullmatch(r"[0-9a-f]{64}", payload["binding_sha256"]) is None
        ):
            raise BadRequest("Request revision or binding digest is invalid")
        if not all(
            isinstance(payload[k], str) and payload[k].strip()
            for k in (
                "decision",
                "expected_revision",
                "policy_version",
                "idempotency_key",
                "reason",
            )
        ):
            raise BadRequest(
                "Exact decision binding and a decision reason are required"
            )
        if payload["decision"] not in {"APPROVE", "REJECT"}:
            raise BadRequest("decision must be APPROVE or REJECT")
        decision = ApprovalDecision(
            approval_request_id=approval_request_id,
            decision=payload["decision"],
            request_revision=payload["request_revision"],
            binding_sha256=payload["binding_sha256"],
            expected_revision=payload["expected_revision"],
            policy_version=payload["policy_version"],
            idempotency_key=payload["idempotency_key"],
            reason=payload["reason"],
            actor=derive_actor_context(auth.session, None),
            authenticated=auth,
            correlation_id=correlation_id_of(request),
            decided_at=clock(),
        )
        body = approvals.decide(decision)
        return JSONResponse(body, headers={"Cache-Control": "no-store"})


def _add_diagnostics_route(app: FastAPI, diagnostics: DiagnosticsService) -> None:
    @app.get("/v1/diagnostics", operation_id="getDiagnostics")
    def get_diagnostics(auth: Session) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        del auth  # any authenticated session may inspect diagnostics
        return JSONResponse(diagnostics.view(), headers={"Cache-Control": "no-store"})


def _add_overview_route(
    app: FastAPI, overview: OverviewService, clock: Callable[[], datetime]
) -> None:
    @app.get("/v1/overview", operation_id="getManufacturingOverview")
    def get_overview(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        auth: Session,
        world_id: Ident,
        simulation_run_id: OptIdent = None,
        branch_id: OptIdent = None,
        as_of: AsOf = None,
        limit: Limit = 50,
        cursor: CursorParam = None,
    ) -> JSONResponse:
        try:
            when = datetime.fromisoformat(as_of) if as_of else None
        except ValueError:
            raise BadRequest("as_of is not a valid instant") from None
        query = OverviewQuery(
            world_id=world_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            as_of=when,
            actor=derive_actor_context(auth.session, world_id),
            correlation_id=correlation_id_of(request),
        )
        body = overview.get(
            query,
            limit=limit,
            cursor=cursor,
            now=clock(),
            correlation_id=query.correlation_id,
        )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})


def _add_facility_state_route(
    app: FastAPI, facility_state: FacilityStateService, clock: Callable[[], datetime]
) -> None:
    @app.get("/v1/facility-state", operation_id="getFacilityState")
    def get_facility_state(  # pyright: ignore[reportUnusedFunction]
        request: Request,
        auth: Session,
        world_id: Ident,
        simulation_run_id: OptIdent = None,
        branch_id: OptIdent = None,
        as_of: AsOf = None,
    ) -> JSONResponse:
        try:
            when = datetime.fromisoformat(as_of) if as_of else None
        except ValueError:
            raise BadRequest("as_of is not a valid instant") from None
        query = FacilityStateQuery(
            world_id=world_id,
            simulation_run_id=simulation_run_id,
            branch_id=branch_id,
            as_of=when,
            actor=derive_actor_context(auth.session, world_id),
            correlation_id=correlation_id_of(request),
        )
        body = facility_state.get(
            query,
            now=clock(),
            correlation_id=query.correlation_id,
        )
        return JSONResponse(body, headers={"Cache-Control": "no-store"})


def _clear_login_cookie(response: Response, cookie: CookieSettings) -> None:
    response.delete_cookie(
        key=LOGIN_COOKIE_NAME,
        path="/v1/session",
        secure=secure_cookies(),
        httponly=True,
        samesite="lax",
    )


def _request_redirect_uri(request: Request) -> str | None:
    """Return the request-bound callback only for an explicit allowlisted mode.

    The demo UI is served from both localhost and a Tailscale hostname.  The
    BFF still receives only a relative browser request, so the exact origin is
    selected from the proxy-provided host and scheme.  OIDC settings validate
    the result against their configured redirect allowlist before use.
    """
    if os.environ.get("OPERATIONS_BFF_OIDC_DYNAMIC_REDIRECT") != "1":
        return None
    scheme = (
        request.headers.get("x-forwarded-proto", request.url.scheme)
        .split(",", 1)[0]
        .strip()
    )
    host = request.headers.get("host", request.url.netloc).strip()
    if not scheme or not host or "," in host:
        return None
    return f"{scheme}://{host}/v1/session/callback"


def _add_login_routes(
    app: FastAPI,
    login: LoginService,
    cookie: CookieSettings,
    clock: Callable[[], datetime],
    landing: str,
) -> None:
    @app.get("/v1/session/login", operation_id="startLogin", status_code=302)
    def start_login(request: Request) -> Response:  # pyright: ignore[reportUnusedFunction]
        started = login.start(clock(), redirect_uri=_request_redirect_uri(request))
        response = Response(
            status_code=302,
            headers={"Location": started.location, "Cache-Control": "no-store"},
        )
        # Lax so the cookie survives the provider's top-level redirect back.
        response.set_cookie(
            key=LOGIN_COOKIE_NAME,
            value=started.binding,
            max_age=started.max_age_seconds,
            path="/v1/session",
            secure=secure_cookies(),
            httponly=True,
            samesite="lax",
        )
        return response

    @app.get("/v1/session/callback", operation_id="completeLogin", status_code=302)
    def complete_login(request: Request, code: Param, state: Param) -> Response:  # pyright: ignore[reportUnusedFunction]
        now = clock()
        try:
            record = login.complete(
                code=code,
                state=state,
                binding=request.cookies.get(LOGIN_COOKIE_NAME),
                previous_session_id=request.cookies.get(COOKIE_NAME),
                now=now,
            )
        except BffError as exc:
            # The transaction is spent whatever the outcome; drop its cookie.
            failure = error_response(exc, correlation_id_of(request))
            _clear_login_cookie(failure, cookie)
            return failure
        response = Response(
            status_code=302,
            headers={"Location": landing, "Cache-Control": "no-store"},
        )
        write_session_cookie(response, record, cookie, now)
        _clear_login_cookie(response, cookie)
        return response


def _add_inspection_routes(app: FastAPI, reader: InspectionReader) -> None:
    from .inspection import image, lookup

    headers = {
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }

    @app.get("/v1/inspections", operation_id="getInspection")
    def inspection(
        auth: Session, world_id: Ident, observation_id: Ident
    ) -> JSONResponse:  # pyright: ignore[reportUnusedFunction]
        grant = lookup(
            reader, derive_actor_context(auth.session, world_id), observation_id
        )
        return JSONResponse(grant.observation, headers=headers)

    @app.get("/v1/inspections/image", operation_id="getInspectionImage")
    def artifact(
        auth: Session,
        world_id: Ident,
        observation_id: Ident,
        defect_id: OptIdent = None,
    ) -> Response:  # pyright: ignore[reportUnusedFunction]
        grant = lookup(
            reader, derive_actor_context(auth.session, world_id), observation_id
        )
        return Response(
            image(reader, grant, defect_id), media_type="image/png", headers=headers
        )
