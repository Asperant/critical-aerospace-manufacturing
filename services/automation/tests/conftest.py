"""Shared fixtures: the SDK test server, started once per module that asks for it."""

from temporal_server import engine

__all__ = ["engine"]
