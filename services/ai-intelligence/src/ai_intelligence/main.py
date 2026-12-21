"""Uvicorn entry point for the authenticated AI application."""

from .application import app_from_environment

app = app_from_environment()
