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
DEFAULT_MAX_CONCURRENT_PER_OWNER = 16
DEFAULT_EXECUTION_CONFIG = Path("/etc/cap-plane-queue/execution-config.json")


def configured_max_concurrent(
    config_path: Path = DEFAULT_EXECUTION_CONFIG,
) -> int:
    """Return configurable per-owner concurrent execution capacity."""
    raw_env = os.environ.get("CAP_MAX_CONCURRENT_PER_OWNER")
    if raw_env:
        try:
            val = int(raw_env)
            if val >= 1:
                return val
        except ValueError:
            pass
    if config_path.is_file():
        try:
            cfg = json.loads(config_path.read_text(encoding="utf-8"))
            val = int(cfg.get("max_concurrent_per_owner", 0))
            if val >= 1:
                return val
        except Exception:
            pass
    return DEFAULT_MAX_CONCURRENT_PER_OWNER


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


CANONICAL_OWNERS: dict[str, str] = {
    "asrin": "Asrın Dündar",
    "selman": "Selman Özdemir",
    "batuhan": "Batuhan Kaya",
    "yavuz": "Yavuz Gümüş",
}
DEFAULT_POLICY_PATH = Path("/etc/cap-plane-queue/transition-policy.json")


def _verify_canonical_wp_owner(
    wp_id: str,
    caller_profile: str,
    policy_path: Path = DEFAULT_POLICY_PATH,
) -> None:
    """Enforce canonical WP ownership from installed transition-policy.json (fail-closed)."""
    if caller_profile not in CANONICAL_OWNERS:
        raise LeaseError("INVALID_CALLER_PROFILE")
    if not policy_path.is_file():
        raise LeaseError("POLICY_UNAVAILABLE")
    policy = json.loads(policy_path.read_text(encoding="utf-8"))
    ctx = (policy.get("contexts") or {}).get(wp_id)
    if not isinstance(ctx, dict):
        raise LeaseError("UNKNOWN_WP")
    owner_name = ((ctx.get("work_package") or {}).get("primary_owner") or {}).get(
        "canonical_name"
    )
    if owner_name != CANONICAL_OWNERS[caller_profile]:
        raise LeaseError("OWNERSHIP_CONFLICT")


def adopt_lease(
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
    """Adopt an existing active WP into a lease (idempotent for same session/worktree)."""

    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        _expire_stale(data, now)
        existing = data["leases"].get(wp_id)
        if existing and existing.get("execution_state") == "ACTIVE":
            if (
                existing.get("canonical_owner") == canonical_owner
                and existing.get("session_id") == session_id
                and existing.get("worktree_id") == worktree_id
            ):
                existing["renewed_at"] = now.isoformat()
                existing["expires_at"] = (
                    now + dt.timedelta(seconds=ttl_seconds)
                ).isoformat()
                _save_store(store_path, data)
                return existing
            raise LeaseError("ALREADY_LEASED")
        owner_active = [
            v
            for v in data["leases"].values()
            if v.get("canonical_owner") == canonical_owner
            and v.get("execution_state") == "ACTIVE"
        ]
        if len(owner_active) >= max_concurrent:
            raise LeaseError("CAPACITY_EXHAUSTED")
        prev_gen = int(existing.get("lease_generation", 0)) if existing else 0
        rec = {
            "wp_id": wp_id,
            "canonical_owner": canonical_owner,
            "session_id": session_id,
            "agent_id": agent_id,
            "worktree_id": worktree_id,
            "lease_id": str(uuid.uuid4()),
            "lease_generation": prev_gen + 1,
            "acquired_at": now.isoformat(),
            "renewed_at": now.isoformat(),
            "expires_at": (now + dt.timedelta(seconds=ttl_seconds)).isoformat(),
            "execution_state": "ACTIVE",
            "adopted": True,
        }
        data["leases"][wp_id] = rec
        _save_store(store_path, data)
        return rec

    return _with_lock(lock_path, _op)


def inspect_lease(
    *,
    wp_id: str,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, Any]:
    """Return the current lease record for wp_id after expiring stale leases."""

    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        _expire_stale(data, now)
        _save_store(store_path, data)
        rec = data["leases"].get(wp_id)
        return (
            rec
            if isinstance(rec, dict)
            else {"wp_id": wp_id, "execution_state": "NONE"}
        )

    return _with_lock(lock_path, _op)


def recover_expired_leases(
    *,
    store_path: Path = DEFAULT_LEASE_PATH,
    lock_path: Path = DEFAULT_LEASE_LOCK,
    now_fn=_now,
) -> dict[str, Any]:
    """Expire stale leases without altering WP lifecycle or worktrees."""

    def _op() -> dict[str, Any]:
        now = now_fn()
        data = _load_store(store_path)
        expired = _expire_stale(data, now)
        _save_store(store_path, data)
        return {
            "expired_count": expired,
            "active_count": sum(
                1
                for v in data["leases"].values()
                if v.get("execution_state") == "ACTIVE"
            ),
        }

    return _with_lock(lock_path, _op)


def _main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        description="CAP execution lease manager (CHG-113/CHG-123)"
    )
    parser.add_argument("--caller-profile", default=None)
    parser.add_argument("--policy-path", type=Path, default=DEFAULT_POLICY_PATH)
    sub = parser.add_subparsers(dest="cmd", required=True)
    for name in ("acquire", "adopt", "renew", "release", "inspect", "recover", "list"):
        sp = sub.add_parser(name)
        if name in {"acquire", "adopt", "renew", "release", "inspect"}:
            sp.add_argument("--wp-id", required=True)
        if name in {"acquire", "adopt"}:
            sp.add_argument("--owner", default=None)
            sp.add_argument("--session-id", required=True)
            sp.add_argument("--agent-id", required=True)
            sp.add_argument("--worktree-id", required=True)
            sp.add_argument(
                "--max-concurrent",
                type=int,
                default=configured_max_concurrent(),
            )
            sp.add_argument("--ttl-seconds", type=int, default=DEFAULT_TTL_SECONDS)
        if name in {"renew", "release"}:
            sp.add_argument("--lease-id", required=True)
            sp.add_argument("--lease-generation", type=int, required=True)
        if name == "list":
            sp.add_argument("--owner", default=None)
    args = parser.parse_args(argv)
    try:
        caller = args.caller_profile
        if caller is not None and caller not in CANONICAL_OWNERS:
            raise LeaseError("INVALID_CALLER_PROFILE")
        if (
            hasattr(args, "owner")
            and args.owner is not None
            and caller is not None
            and args.owner != caller
        ):
            raise LeaseError("CROSS_PROFILE_DENIED")
        eff_owner = caller if caller is not None else getattr(args, "owner", None)

        if args.cmd in {"acquire", "adopt", "inspect"} and caller is not None:
            _verify_canonical_wp_owner(args.wp_id, caller, policy_path=args.policy_path)

        if args.cmd in {"renew", "release"} and caller is not None:
            cur = inspect_lease(wp_id=args.wp_id)
            if (
                cur.get("execution_state") == "ACTIVE"
                and cur.get("canonical_owner") != caller
            ):
                raise LeaseError("CROSS_PROFILE_DENIED")
            if cur.get("execution_state") == "NONE":
                _verify_canonical_wp_owner(
                    args.wp_id, caller, policy_path=args.policy_path
                )

        if args.cmd == "acquire":
            if not eff_owner:
                raise LeaseError("OWNER_REQUIRED")
            res = acquire_lease(
                wp_id=args.wp_id,
                canonical_owner=eff_owner,
                session_id=args.session_id,
                agent_id=args.agent_id,
                worktree_id=args.worktree_id,
                ttl_seconds=args.ttl_seconds,
                max_concurrent=args.max_concurrent,
            )
        elif args.cmd == "adopt":
            if not eff_owner:
                raise LeaseError("OWNER_REQUIRED")
            res = adopt_lease(
                wp_id=args.wp_id,
                canonical_owner=eff_owner,
                session_id=args.session_id,
                agent_id=args.agent_id,
                worktree_id=args.worktree_id,
                ttl_seconds=args.ttl_seconds,
                max_concurrent=args.max_concurrent,
            )
        elif args.cmd == "renew":
            res = renew_lease(
                wp_id=args.wp_id,
                lease_id=args.lease_id,
                lease_generation=args.lease_generation,
            )
        elif args.cmd == "release":
            res = release_lease(
                wp_id=args.wp_id,
                lease_id=args.lease_id,
                lease_generation=args.lease_generation,
            )
        elif args.cmd == "inspect":
            res = inspect_lease(wp_id=args.wp_id)
        elif args.cmd == "recover":
            res = recover_expired_leases()
        else:
            res = active_leases(canonical_owner=eff_owner)
        print(json.dumps(res, sort_keys=True))
        return 0
    except LeaseError as exc:
        print(json.dumps({"status": "DENIED", "reason": exc.code}, sort_keys=True))
        return 2


if __name__ == "__main__":
    raise SystemExit(_main())
