#!/usr/bin/python3
"""Versioned Execution Lease Model (CHG-108 / F-007).

Separates canonical human ownership from autonomous agent execution sessions.
A lease never grants product authority or DONE authorization, and lease expiry
never mutates WP lifecycle state or destroys worktree changes.
"""

import datetime as dt
import fcntl
import json
import os
import tempfile
import uuid
from pathlib import Path
from typing import Any

LEASE_SCHEMA = "cap-execution-lease-v1"
DEFAULT_LEASE_PATH = Path("/var/lib/cap-plane-leases/leases.json")
DEFAULT_LEASE_LOCK = Path("/run/cap-plane-lease.lock")
DEFAULT_TTL_SECONDS = 3600
DEFAULT_MAX_CONCURRENT_PER_OWNER = 3


class LeaseError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _parse_iso(val: str) -> dt.datetime:
    return dt.datetime.fromisoformat(val.replace("Z", "+00:00"))


def _with_lock(lock_path: Path, fn):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "r+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        return fn()


def _load_store(store_path: Path) -> dict[str, Any]:
    if not store_path.is_file():
        return {"schema": LEASE_SCHEMA, "leases": {}, "generations": {}}
    data = json.loads(store_path.read_text(encoding="utf-8"))
    if data.get("schema") != LEASE_SCHEMA:
        raise LeaseError("INVALID_LEASE_STORE_SCHEMA")
    data.setdefault("leases", {})
    data.setdefault("generations", {})
    return data


def _save_store(store_path: Path, data: dict[str, Any]) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".leases-", suffix=".json", dir=store_path.parent
    )
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, store_path)
    except Exception:
        if tmp.exists():
            tmp.unlink()
        raise


def _expire_stale(data: dict[str, Any], now: dt.datetime) -> int:
    expired = 0
    for _wp_id, lease in list(data["leases"].items()):
        if (
            lease.get("execution_state") == "ACTIVE"
            and _parse_iso(lease["expires_at"]) <= now
        ):
            lease["execution_state"] = "EXPIRED"
            expired += 1
    return expired


def acquire_lease(
    *,
    wp_id: str,
    canonical_owner: str,
    session_id: str,
    agent_id: str,
    worktree_id: str,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    max_concurrent: int = DEFAULT_MAX_CONCURRENT_PER_OWNER,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, Any]:
    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        _expire_stale(data, now)
        existing = data["leases"].get(wp_id)
        if existing and existing.get("execution_state") == "ACTIVE":
            if (
                existing.get("session_id") == session_id
                and existing.get("agent_id") == agent_id
            ):
                # Idempotent re-acquire by same session
                return existing
            raise LeaseError("ALREADY_LEASED")
        active_for_owner = [
            row
            for row in data["leases"].values()
            if row.get("execution_state") == "ACTIVE"
            and row.get("canonical_owner") == canonical_owner
        ]
        if len(active_for_owner) >= max_concurrent:
            raise LeaseError("CAPACITY_EXHAUSTED")
        gen = int(data["generations"].get(wp_id, 0)) + 1
        data["generations"][wp_id] = gen
        lease = {
            "schema": LEASE_SCHEMA,
            "lease_id": str(uuid.uuid4()),
            "lease_generation": gen,
            "session_id": session_id,
            "agent_id": agent_id,
            "canonical_owner": canonical_owner,
            "wp_id": wp_id,
            "worktree_id": worktree_id,
            "acquired_at": now.isoformat(),
            "renewed_at": now.isoformat(),
            "expires_at": (now + dt.timedelta(seconds=ttl_seconds)).isoformat(),
            "execution_state": "ACTIVE",
        }
        data["leases"][wp_id] = lease
        _save_store(store_path, data)
        return lease

    return _with_lock(lock_path, _op)


def renew_lease(
    *,
    wp_id: str,
    lease_id: str,
    lease_generation: int,
    ttl_seconds: int = DEFAULT_TTL_SECONDS,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, Any]:
    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        _expire_stale(data, now)
        lease = data["leases"].get(wp_id)
        if not lease or lease.get("execution_state") != "ACTIVE":
            raise LeaseError("LEASE_NOT_ACTIVE")
        if (
            lease.get("lease_id") != lease_id
            or lease.get("lease_generation") != lease_generation
        ):
            raise LeaseError("STALE_LEASE_FENCING_REJECTED")
        lease["renewed_at"] = now.isoformat()
        lease["expires_at"] = (now + dt.timedelta(seconds=ttl_seconds)).isoformat()
        _save_store(store_path, data)
        return lease

    return _with_lock(lock_path, _op)


def release_lease(
    *,
    wp_id: str,
    lease_id: str,
    lease_generation: int,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, Any]:
    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        lease = data["leases"].get(wp_id)
        if not lease:
            raise LeaseError("LEASE_NOT_FOUND")
        if (
            lease.get("lease_id") != lease_id
            or lease.get("lease_generation") != lease_generation
        ):
            raise LeaseError("STALE_LEASE_FENCING_REJECTED")
        if lease.get("execution_state") == "RELEASED":
            return lease
        lease["execution_state"] = "RELEASED"
        lease["released_at"] = now.isoformat()
        _save_store(store_path, data)
        return lease

    return _with_lock(lock_path, _op)


def verify_fencing(
    *,
    wp_id: str,
    lease_id: str,
    lease_generation: int,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, Any]:
    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        _expire_stale(data, now)
        lease = data["leases"].get(wp_id)
        if not lease or lease.get("execution_state") != "ACTIVE":
            raise LeaseError("STALE_WRITER_REJECTED")
        if (
            lease.get("lease_id") != lease_id
            or lease.get("lease_generation") != lease_generation
        ):
            raise LeaseError("STALE_WRITER_REJECTED")
        return lease

    return _with_lock(lock_path, _op)


def active_leases(
    *,
    canonical_owner: str | None = None,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, dict[str, Any]]:
    def _op() -> dict[str, dict[str, Any]]:
        now = now_fn()
        data = _load_store(store_path)
        _expire_stale(data, now)
        return {
            wp: row
            for wp, row in data["leases"].items()
            if row.get("execution_state") == "ACTIVE"
            and (
                canonical_owner is None or row.get("canonical_owner") == canonical_owner
            )
        }

    return _with_lock(lock_path, _op)
