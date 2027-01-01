"""Composition root: reads runtime settings and wires the existing parts.

No behaviour lives here. Required configuration has no default, so a missing
or invalid value stops start-up with a message naming the setting. The stores
are in memory, so one process serves all sessions; a shared store is a later
decision.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, cast

import httpx
from cap_observability.system_health import Target
from cap_observability.telemetry import configure
from fastapi import FastAPI

from .ai_application import AIApplicationHTTPClient, mount_ai_application_route
from .api import create_app, utc_now
from .approval_center import ApprovalCenterService
from .config import CookieSettings, LoginConfig, SessionConfig
from .core_credentials import core_order_query_credentials
from .core_order_query import CoreOrderQueryHTTPClient
from .core_query_route import mount_core_order_query_route
from .delegated_service_credentials import (
    ai_run_credentials,
    ai_run_read_credentials,
    automation_history_read_credentials,
    hitl_decide_credentials,
    hitl_read_credentials,
)
from .delegation import (
    ActorContextSigningConfigurationError,
    actor_context_signer_from_environment,
)
from .diagnostics import DiagnosticsService
from .facility_state import FacilityStateService
from .hitl_http import HitlApprovalHTTPClient
from .incident_timeline import (
    AutomationHistoryHTTPClient,
    IncidentTimelineService,
    ScopedTokenProvider,
)
from .inspection import InspectionReader
from .login import InMemoryLoginStore, LoginService
from .observability import SERVICE, SERVICE_VERSION
from .oidc import OidcIdentityProvider, OidcSettings
from .overview import OverviewService
from .session import InMemorySessionStore, SessionManager

PREFIX = "OPERATIONS_BFF_"
SAME_SITE = PREFIX + "COOKIE_SAMESITE"
SESSION_ABSOLUTE = PREFIX + "SESSION_ABSOLUTE_TTL_SECONDS"
SESSION_IDLE = PREFIX + "SESSION_IDLE_TTL_SECONDS"
SESSION_ROTATE = PREFIX + "SESSION_ROTATE_AFTER_SECONDS"
LOGIN_TTL = PREFIX + "LOGIN_TTL_SECONDS"
LOGIN_MAX_PENDING = PREFIX + "LOGIN_MAX_PENDING"
POST_LOGIN_PATH = PREFIX + "POST_LOGIN_PATH"
CORE_URL = PREFIX + "CORE_URL"
CORE_WORLD_ID = PREFIX + "CORE_WORLD_ID"
AI_URL = PREFIX + "AI_URL"
AI_WORLD_ID = PREFIX + "AI_WORLD_ID"
HITL_URL = PREFIX + "HITL_URL"
HITL_WORLD_ID = PREFIX + "HITL_WORLD_ID"
HITL_RUN_ID = PREFIX + "HITL_RUN_ID"
HITL_BRANCH_ID = PREFIX + "HITL_BRANCH_ID"
AUTOMATION_HISTORY_URL = PREFIX + "AUTOMATION_HISTORY_URL"
ACTOR_SIGNING_KEY_FILE = PREFIX + "ACTOR_CONTEXT_PRIVATE_KEY_FILE"


class ConfigurationError(ValueError):
    """Start-up configuration is missing or invalid; lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("invalid configuration: " + "; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class RuntimeSettings:
    oidc: OidcSettings
    cookie: CookieSettings
    session: SessionConfig
    login: LoginConfig
    post_login_path: str
    core_url: str | None = None
    core_world_id: str | None = None
    ai_url: str | None = None
    ai_world_id: str | None = None
    hitl_url: str | None = None
    hitl_world_id: str | None = None
    hitl_run_id: str | None = None
    hitl_branch_id: str | None = None
    automation_history_url: str | None = None
    actor_context_private_key_file: str | None = None

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> RuntimeSettings:
        problems: list[str] = []

        def text(name: str) -> str | None:
            value = environ.get(name, "").strip()
            return value or None

        def seconds(name: str, required: bool) -> timedelta | None:
            raw = text(name)
            if raw is None:
                if required:
                    problems.append(f"{name} is required")
                return None
            if not raw.isdecimal() or int(raw) <= 0:
                problems.append(f"{name} must be a positive whole number of seconds")
                return None
            return timedelta(seconds=int(raw))

        same_site = text(SAME_SITE)
        if same_site is None:
            problems.append(f"{SAME_SITE} is required (strict or lax)")
        elif same_site not in ("strict", "lax"):
            problems.append(f"{SAME_SITE} must be strict or lax")
        absolute = seconds(SESSION_ABSOLUTE, True)
        idle = seconds(SESSION_IDLE, True)
        rotate = seconds(SESSION_ROTATE, True)
        login_ttl = seconds(LOGIN_TTL, False)
        pending_raw = text(LOGIN_MAX_PENDING)
        pending: int | None = None
        if pending_raw is not None:
            if pending_raw.isdecimal() and int(pending_raw) >= 1:
                pending = int(pending_raw)
            else:
                problems.append(f"{LOGIN_MAX_PENDING} must be a positive whole number")
        oidc: OidcSettings | None = None
        try:
            oidc = OidcSettings.from_environ(environ)
        except ValueError as exc:
            problems.append(str(exc))
        session: SessionConfig | None = None
        if absolute and idle and rotate:
            try:
                session = SessionConfig(absolute, idle, rotate)
            except ValueError as exc:
                problems.append(str(exc))
        login_defaults = LoginConfig()
        login: LoginConfig | None = None
        try:
            login = LoginConfig(
                ttl=login_ttl or login_defaults.ttl,
                max_pending=pending or login_defaults.max_pending,
            )
        except ValueError as exc:
            problems.append(str(exc))
        post_login = text(POST_LOGIN_PATH) or "/"
        if not post_login.startswith("/") or post_login.startswith("//"):
            problems.append(f"{POST_LOGIN_PATH} must be a same-origin absolute path")
        core_url = text(CORE_URL)
        core_world = text(CORE_WORLD_ID)
        ai_url = text(AI_URL)
        ai_world = text(AI_WORLD_ID)
        hitl_url = text(HITL_URL)
        hitl_world = text(HITL_WORLD_ID)
        hitl_run = text(HITL_RUN_ID)
        hitl_branch = text(HITL_BRANCH_ID)
        automation_history_url = text(AUTOMATION_HISTORY_URL)
        if automation_history_url and not automation_history_url.startswith(
            ("http://", "https://")
        ):
            problems.append(f"{AUTOMATION_HISTORY_URL} must be an absolute HTTP(S) URL")
        actor_key = text(ACTOR_SIGNING_KEY_FILE)
        credential_names = (
            "OPERATIONS_BFF_CORE_TOKEN_URL",
            "OPERATIONS_BFF_CORE_CLIENT_ID",
            "OPERATIONS_BFF_CORE_SCOPE",
            "OPERATIONS_BFF_CORE_CLIENT_SECRET",
        )
        present_credentials = [bool(text(name)) for name in credential_names]
        core_enabled = (
            core_url is not None or core_world is not None or any(present_credentials)
        )
        if core_enabled:
            if not core_url:
                problems.append(f"{CORE_URL} is required when Core query is enabled")
            if not core_world:
                problems.append(
                    f"{CORE_WORLD_ID} is required when Core query is enabled"
                )
            for name, present in zip(
                credential_names, present_credentials, strict=True
            ):
                if not present:
                    problems.append(f"{name} is required when Core query is enabled")
            if core_url and not core_url.startswith(("http://", "https://")):
                problems.append(f"{CORE_URL} must be an absolute HTTP(S) URL")
        ai_enabled = any((ai_url, ai_world))
        if ai_enabled:
            if not ai_url:
                problems.append(f"{AI_URL} is required when AI invocation is enabled")
            elif not ai_url.startswith(("http://", "https://")):
                problems.append(f"{AI_URL} must be an absolute HTTP(S) URL")
            if not ai_world:
                problems.append(
                    f"{AI_WORLD_ID} is required when AI invocation is enabled"
                )
        hitl_enabled = any((hitl_url, hitl_world, hitl_run, hitl_branch))
        if hitl_enabled:
            if not hitl_url:
                problems.append(f"{HITL_URL} is required when HITL is enabled")
            elif not hitl_url.startswith(("http://", "https://")):
                problems.append(f"{HITL_URL} must be an absolute HTTP(S) URL")
            for name, value in (
                (HITL_WORLD_ID, hitl_world),
                (HITL_RUN_ID, hitl_run),
                (HITL_BRANCH_ID, hitl_branch),
            ):
                if not value:
                    problems.append(f"{name} is required when HITL is enabled")
        if (ai_enabled or hitl_enabled) and not actor_key:
            problems.append(
                f"{ACTOR_SIGNING_KEY_FILE} is required when AI or HITL is enabled"
            )
        if ai_enabled or hitl_enabled or automation_history_url:
            if not text("CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET"):
                problems.append(
                    "CAP_KEYCLOAK_OPERATIONS_BFF_CLIENT_SECRET is required when an authenticated BFF service query is enabled"
                )
        elif actor_key:
            problems.append(
                f"{ACTOR_SIGNING_KEY_FILE} is set but no AI or HITL service is configured"
            )
        if problems or oidc is None or session is None or login is None:
            raise ConfigurationError(problems)
        return cls(
            oidc=oidc,
            cookie=CookieSettings(same_site=cast(Literal["strict", "lax"], same_site)),
            session=session,
            login=login,
            post_login_path=post_login,
            core_url=core_url,
            core_world_id=core_world,
            ai_url=ai_url,
            ai_world_id=ai_world,
            hitl_url=hitl_url,
            hitl_world_id=hitl_world,
            hitl_run_id=hitl_run,
            hitl_branch_id=hitl_branch,
            automation_history_url=automation_history_url,
            actor_context_private_key_file=actor_key,
        )


def build_app(
    settings: RuntimeSettings,
    *,
    http_client: httpx.Client | None = None,
    clock: Callable[[], datetime] = utc_now,
    inspections: InspectionReader | None = None,
    overview: OverviewService | None = None,
    facility_state: FacilityStateService | None = None,
    approval_center: ApprovalCenterService | None = None,
    actor_context_signer=None,
    automation_history_credentials: ScopedTokenProvider | None = None,
    health_targets: Sequence[Target] | None = None,
) -> FastAPI:
    """Wire settings, OIDC adapter, stores, services and the transport adapter.

    Building performs no network call; the provider is first contacted by the
    first login. A client passed in is owned by the caller. The overview route is
    mounted only when a service is supplied; no real backend adapter exists yet,
    so the process entrypoint leaves it off. Diagnostics are mounted only with
    health targets: without them there is nothing to report.
    """
    client = http_client or httpx.Client()
    owned = http_client is None
    telemetry = configure(SERVICE, SERVICE_VERSION)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            yield
        finally:
            try:
                telemetry.shutdown()
            finally:
                if owned:
                    client.close()

    sessions = SessionManager(InMemorySessionStore(), settings.session)
    login = LoginService(
        OidcIdentityProvider(settings.oidc, client),
        InMemoryLoginStore(),
        sessions,
        settings.login,
    )
    signer = actor_context_signer
    if signer is None and (settings.ai_url or settings.hitl_url):
        try:
            signer = actor_context_signer_from_environment()
        except ActorContextSigningConfigurationError as exc:
            raise ConfigurationError([str(exc)]) from exc
    if settings.hitl_url and approval_center is None:
        hitl_world_id = settings.hitl_world_id
        hitl_run_id = settings.hitl_run_id
        hitl_branch_id = settings.hitl_branch_id
        if hitl_world_id is None or hitl_run_id is None or hitl_branch_id is None:
            raise ConfigurationError(["HITL scope configuration is incomplete"])
        if signer is None:
            raise ConfigurationError(["HITL ActorContext signer is unavailable"])
        approval_center = ApprovalCenterService(
            HitlApprovalHTTPClient(
                base_url=settings.hitl_url,
                world_id=hitl_world_id,
                run_id=hitl_run_id,
                branch_id=hitl_branch_id,
                read_credentials=hitl_read_credentials(),
                decide_credentials=hitl_decide_credentials(),
                actor_signer=signer,
                http_client=client,
                clock=clock,
            )
        )
    incident_timeline = None
    if settings.automation_history_url:
        if automation_history_credentials is None:
            try:
                automation_history_credentials = automation_history_read_credentials()
            except ValueError as error:
                raise ConfigurationError([str(error)]) from error
        incident_timeline = IncidentTimelineService(
            AutomationHistoryHTTPClient(
                base_url=settings.automation_history_url,
                credentials=automation_history_credentials,
                http_client=client,
            )
        )
    app = create_app(
        sessions,
        cookie=settings.cookie,
        clock=clock,
        login=login,
        post_login_redirect=settings.post_login_path,
        lifespan=lifespan,
        inspections=inspections,
        overview=overview,
        facility_state=facility_state,
        approval_center=approval_center,
        incident_timeline=incident_timeline,
        health_environment_id=telemetry.resource["deployment.environment.name"],
        diagnostics=None
        if health_targets is None
        else DiagnosticsService(telemetry.resource, health_targets),
    )
    if settings.core_url and settings.core_world_id:
        mount_core_order_query_route(
            app,
            sessions=sessions,
            client=CoreOrderQueryHTTPClient(
                base_url=settings.core_url,
                token_provider=core_order_query_credentials(),
                client=client,
            ),
            core_world_id=settings.core_world_id,
            clock=clock,
        )
    if settings.ai_url and settings.ai_world_id:
        if signer is None:
            raise ConfigurationError(["AI ActorContext signer is unavailable"])
        mount_ai_application_route(
            app,
            sessions=sessions,
            client=AIApplicationHTTPClient(
                base_url=settings.ai_url,
                service_credentials=ai_run_credentials(),
                read_service_credentials=ai_run_read_credentials(),
                actor_signer=signer,
                http_client=client,
                world_id=settings.ai_world_id,
            ),
            clock=clock,
        )
    return app
