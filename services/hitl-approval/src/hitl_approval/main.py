"""ASGI entry point for the authenticated approval authority."""

from __future__ import annotations

from fastapi import FastAPI

from .api import app_from_environment


def create_app() -> FastAPI:
    """Construct the app only from explicit production identity and DB config."""
    return app_from_environment()
