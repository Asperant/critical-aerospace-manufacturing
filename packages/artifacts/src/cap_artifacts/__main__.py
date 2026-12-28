"""Operator commands (WP-OBJ-001).

    python -m cap_artifacts ensure-buckets   # admin identity (CAP_S3_ADMIN_*)
    python -m cap_artifacts consistency      # writer identity + CAP_ARTIFACT_REGISTRY_DSN
    python -m cap_artifacts expire [--days N] [--dry-run]
                                             # WP-OBJ-002: RC-D versions unchanged for N days
                                             # (default 7) are deleted, tombstone kept;
                                             # writer identity + CAP_ARTIFACT_REGISTRY_DSN

Exit 0 on success / consistent, 1 on findings, 2 on configuration errors.
Credentials and DSNs are never printed.
"""

from __future__ import annotations

import os
import sys

from cap_artifacts.errors import StoreError
from cap_artifacts.store import ArtifactStore, S3Client, StoreConfig


def ensure_buckets() -> int:
    client = S3Client(StoreConfig.from_env(role="admin"))
    try:
        for bucket in ArtifactStore(client).ensure_buckets():
            print(f"bucket ready: {bucket}")
    finally:
        client.close()
    return 0


def consistency() -> int:
    from cap_artifacts.registry import Registry, check_consistency

    dsn = os.environ.get("CAP_ARTIFACT_REGISTRY_DSN", "")
    if not dsn:
        print("CAP_ARTIFACT_REGISTRY_DSN is not set", file=sys.stderr)
        return 2
    client = S3Client(StoreConfig.from_env())
    try:
        registry = Registry.connect(dsn)
    except Exception:  # connection errors may echo connection details; never print them
        client.close()
        print("cannot connect to the artifact registry", file=sys.stderr)
        return 2
    try:
        report = check_consistency(registry, client.iter_keys)
    finally:
        registry.close()
        client.close()
    for title, items in (
        ("missing bytes", report.missing_bytes),
        ("orphan objects", report.orphan_objects),
        ("stale in flight", report.stale_in_flight),
    ):
        for item in items:
            print(f"{title}: {item}")
    print("CONSISTENT" if report.consistent else "INCONSISTENT")
    return 0 if report.consistent else 1


def expire(options: list[str]) -> int:
    import argparse
    import datetime as dt

    from cap_artifacts.registry import Registry
    from cap_artifacts.retention import DEFAULT_DAYS
    from cap_artifacts.retention import expire as run_expiry

    parser = argparse.ArgumentParser(prog="python -m cap_artifacts expire")
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(options)
    if args.days < 1:
        print("--days must be at least 1", file=sys.stderr)
        return 2
    dsn = os.environ.get("CAP_ARTIFACT_REGISTRY_DSN", "")
    if not dsn:
        print("CAP_ARTIFACT_REGISTRY_DSN is not set", file=sys.stderr)
        return 2
    client = S3Client(StoreConfig.from_env())
    try:
        registry = Registry.connect(dsn)
    except Exception:  # connection errors may echo connection details; never print them
        client.close()
        print("cannot connect to the artifact registry", file=sys.stderr)
        return 2
    try:
        report = run_expiry(
            registry,
            client.delete_object,
            older_than=dt.timedelta(days=args.days),
            dry_run=args.dry_run,
        )
    finally:
        registry.close()
        client.close()
    for title, items in (
        ("would expire", report.planned),
        ("deleted", report.deleted),
        ("skipped", report.skipped),
        ("failed", report.failed),
    ):
        for item in items:
            print(f"{title}: {item}")
    print(
        f"expiry: {len(report.deleted)} deleted, {len(report.planned)} planned, "
        f"{len(report.skipped)} skipped, {len(report.failed)} failed"
    )
    return 0 if report.clean else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if args[:1] == ["expire"]:
        try:
            return expire(args[1:])
        except StoreError as exc:
            print(f"expire failed: {exc}", file=sys.stderr)
            return 2
    commands = {"ensure-buckets": ensure_buckets, "consistency": consistency}
    if len(args) != 1 or args[0] not in commands:
        print(
            f"usage: python -m cap_artifacts {{{'|'.join([*commands, 'expire'])}}}",
            file=sys.stderr,
        )
        return 2
    try:
        return commands[args[0]]()
    except StoreError as exc:
        print(f"{args[0]} failed: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
