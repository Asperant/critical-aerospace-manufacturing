"""Application entrypoint: ``create_app()`` is an ASGI factory.

Run it with any ASGI server in factory mode, for example
``<server> operations_bff.main:create_app --factory``.
"""

from __future__ import annotations

import os

from fastapi import FastAPI

from .bounded_auth import refuse_requested_test_auth
from .composition import RuntimeSettings, build_app
from .observability import configure_access_log


def create_app() -> FastAPI:
    """Read the process environment and fail fast if configuration is unusable."""
    refuse_requested_test_auth(os.environ)  # FR-SEC-008: before anything starts
    configure_access_log()
    return build_app(RuntimeSettings.from_environ(os.environ))
