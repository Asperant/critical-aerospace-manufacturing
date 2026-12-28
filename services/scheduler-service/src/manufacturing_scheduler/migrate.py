"""Scheduler migration facade delegating database access to cap_scheduler_store."""

from cap_scheduler_store.migrate import VERSION, migrate, migrate_from_env

__all__ = ["VERSION", "migrate", "migrate_from_env"]
