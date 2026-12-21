"""Composition root: reads runtime settings and wires the existing parts.

No behaviour lives here. Required configuration has no default, so a missing
or invalid value stops start-up with a message naming the setting. The stores
are in memory, so one process serves all sessions; a shared store is a later
decision.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal, cast

import httpx
from cap_observability.telemetry import configure
from fastapi import FastAPI

from .api import create_app, utc_now
from .approval_center import ApprovalCenterService
from .config import CookieSettings, LoginConfig, SessionConfig
from .core_credentials import core_order_query_credentials
from .core_order_query import CoreOrderQueryHTTPClient
from .core_query_route import mount_core_order_query_route
from .facility_state import FacilityStateService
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
        )


def build_app(
    settings: RuntimeSettings,
    *,
    http_client: httpx.Client | None = None,
    clock: Callable[[], datetime] = utc_now,
    overview: OverviewService | None = None,
    facility_state: FacilityStateService | None = None,
    approval_center: ApprovalCenterService | None = None,
) -> FastAPI:
    """Wire settings, OIDC adapter, stores, services and the transport adapter.

    Building performs no network call; the provider is first contacted by the
    first login. A client passed in is owned by the caller. The overview route is
    mounted only when a service is supplied; no real backend adapter exists yet,
    so the process entrypoint leaves it off.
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
    app = create_app(
        sessions,
        cookie=settings.cookie,
        clock=clock,
        login=login,
        post_login_redirect=settings.post_login_path,
        lifespan=lifespan,
        overview=overview,
        facility_state=facility_state,
        approval_center=approval_center,
        health_environment_id=telemetry.resource["deployment.environment.name"],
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
    return app
