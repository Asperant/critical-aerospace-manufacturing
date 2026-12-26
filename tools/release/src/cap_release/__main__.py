"""Command line: python -m cap_release <command>. Exit 0 ok, 1 problems found, 2 unreadable input."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import socket
import sys
from pathlib import Path
from typing import Any, cast

from cap_release.deploy import DeployError, SystemHost, deploy
from cap_release.environment import (
    build_environment_manifest,
    validate_environment_manifest,
)
from cap_release.manifest import (
    ManifestError,
    build_manifest,
    canonical_bytes,
    validate_manifest,
)
from cap_release.migrations import (
    MigrationError,
    backend_from_environment,
    expected_ledger,
    read_state,
)
from cap_release.record import timestamp, validate_record
from cap_release.registry import RegistryError, check_registry, load_registry
from cap_release.rollback import RollbackError, rollback


def repo_root() -> Path:
    return Path(__file__).resolve().parents[4]


def read_json(path: Path) -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(path.read_text("utf-8")))


def cmd_registry_check(_: argparse.Namespace) -> int:
    problems = check_registry(repo_root())
    for problem in problems:
        print(f"PROBLEM {problem}")
    if problems:
        print(f"FAIL: {len(problems)} registry problem(s)")
        return 1
    count = len(load_registry(repo_root()).images)
    print(
        f"PASS: release/images.json lists {count} image(s); every Dockerfile in the repository is listed"
    )
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    root = repo_root()
    registry = load_registry(root)
    digests: dict[str, str] = {}
    sboms: dict[str, str] = {}
    attests: dict[str, str] = {}
    for path in sorted(Path(args.digests_dir).glob("digest-*.json")):
        item = read_json(path)
        name = path.stem.removeprefix("digest-")
        digests[name] = str(item["digest"])
        if item.get("sbom"):
            sboms[name] = str(item["sbom"])
        if item.get("attestation"):
            attests[name] = str(item["attestation"])
    manifest = build_manifest(
        root,
        registry,
        digests,
        commit=args.commit,
        run_id=args.run_id,
        run_attempt=args.run_attempt,
        run_url=args.run_url,
        created_at=dt.datetime.now(dt.UTC),
        tag=args.tag,
        sbom_location=sboms,
        attestation_location=attests,
    )
    problems = validate_manifest(manifest)
    if problems:
        for problem in problems:
            print(f"PROBLEM {problem}")
        return 1
    Path(args.out).write_bytes(canonical_bytes(manifest) + b"\n")
    print(f"wrote {args.out}: {manifest['release_id']} with {len(digests)} image(s)")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    problems = validate_manifest(read_json(Path(args.manifest)))
    for problem in problems:
        print(f"PROBLEM {problem}")
    print(
        "PASS: manifest is valid"
        if not problems
        else f"FAIL: {len(problems)} problem(s)"
    )
    return 1 if problems else 0


def cmd_validate_record(args: argparse.Namespace) -> int:
    manifest = read_json(Path(args.manifest)) if args.manifest else None
    problems = validate_record(read_json(Path(args.record)), manifest)
    for problem in problems:
        print(f"PROBLEM {problem}")
    print(
        "PASS: record is consistent"
        if not problems
        else f"FAIL: {len(problems)} problem(s)"
    )
    return 1 if problems else 0


def cmd_migration_status(_: argparse.Namespace) -> int:
    """Where the database stands against this checkout's migrations (read only).

    Exit 0 CURRENT, 1 EMPTY or BEHIND (pending migrations), 2 DIVERGED or unreadable.
    """
    root = repo_root()
    registry = load_registry(root)
    if not registry.migrations:
        print(
            json.dumps(
                {
                    "state": "NOT_APPLICABLE",
                    "detail": "the release declares no migration set",
                }
            )
        )
        return 0
    worst = 0
    for migration in registry.migrations:
        expected = expected_ledger(root, migration)
        head = expected[-1].version if expected else ""
        try:
            state = read_state(backend_from_environment(root), expected)
        except MigrationError as exc:
            print(
                json.dumps(
                    {
                        "component": migration.component,
                        "head": head,
                        "state": "UNREADABLE",
                        "detail": str(exc),
                    },
                    sort_keys=True,
                )
            )
            worst = max(worst, 2)
            continue
        print(json.dumps(state.as_dict(migration.component, head), sort_keys=True))
        worst = max(worst, {"CURRENT": 0, "EMPTY": 1, "BEHIND": 1}.get(state.state, 2))
    return worst


def cmd_deploy(args: argparse.Namespace) -> int:
    root = repo_root()
    outcome = deploy(
        read_json(Path(args.manifest)),
        load_registry(root),
        SystemHost(root, profile=args.profile),
        environment_id=args.environment,
        environment_class=args.environment_class,
        runtime_profile=args.profile,
        hardware_profile_id=args.hardware_profile,
    )
    print(json.dumps(outcome.record, indent=2, sort_keys=True))
    return outcome.exit_code


def cmd_environment(args: argparse.Namespace) -> int:
    """What the environment runs now: rebuilt from the live host (01 Item 43 §137)."""
    root = repo_root()
    host = SystemHost(root, profile=args.profile)
    last = host.last_succeeded()
    if last is None:
        print(json.dumps({"error": "no SUCCEEDED deployment record on this host"}))
        return 2
    record, release = last
    environment = build_environment_manifest(
        environment_id=args.environment,
        environment_class=args.environment_class,
        runtime_profile=args.profile,
        host=socket.gethostname(),
        hardware_profile_id=args.hardware_profile,
        release=release,
        registry=load_registry(root),
        observed=host.observed_services(),
        unhealthy=host.unhealthy(),
        generated_at=timestamp(host.now()),
        deployment_record_id=str(record["record_id"]),
    )
    if args.save:
        host.save_environment(environment)
    print(json.dumps(environment, indent=2, sort_keys=True))
    problems = validate_environment_manifest(environment, release)
    return 0 if not problems else 1


def cmd_rollback(args: argparse.Namespace) -> int:
    """Roll back to a known-good release (WP-CICD-005); --plan only checks, changes nothing."""
    # The tool may run from a newer checkout than the release it rolls back to: the
    # host checkout (Compose files, migrations, stack.sh) is the target's own commit.
    root = Path(args.checkout).resolve() if args.checkout else repo_root()
    outcome = rollback(
        load_registry(root),
        SystemHost(root, profile=args.profile, cgroup_parent=args.cgroup_parent),
        to=args.to,
        environment_id=args.environment,
        environment_class=args.environment_class,
        plan_only=args.plan,
        runtime_profile=args.profile,
        hardware_profile_id=args.hardware_profile,
    )
    print(json.dumps(outcome.record, indent=2, sort_keys=True))
    return outcome.exit_code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cap_release")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("registry-check").set_defaults(run=cmd_registry_check)
    manifest = sub.add_parser("manifest")
    manifest.add_argument("--digests-dir", required=True)
    manifest.add_argument("--commit", required=True)
    manifest.add_argument("--run-id", type=int, required=True)
    manifest.add_argument("--run-attempt", type=int, default=1)
    manifest.add_argument("--run-url", required=True)
    manifest.add_argument("--tag")
    manifest.add_argument("--out", required=True)
    manifest.set_defaults(run=cmd_manifest)
    validate = sub.add_parser("validate")
    validate.add_argument("manifest")
    validate.set_defaults(run=cmd_validate)
    record = sub.add_parser("validate-record")
    record.add_argument("record")
    record.add_argument("--manifest")
    record.set_defaults(run=cmd_validate_record)
    sub.add_parser("migration-status").set_defaults(run=cmd_migration_status)
    run = sub.add_parser("deploy")
    run.add_argument("--manifest", required=True)
    run.add_argument("--environment", default="integration")
    run.add_argument("--profile", default="full")
    run.add_argument(
        "--environment-class",
        default="INTEGRATION",
        choices=("LOCAL", "CI", "INTEGRATION", "EVALUATION", "DEMO"),
    )
    run.add_argument(
        "--hardware-profile", help="accepted HardwareProfile id of this host"
    )
    env = sub.add_parser("environment", help="print the live EnvironmentManifest")
    env.add_argument("--environment", default="integration")
    env.add_argument("--profile", default="full")
    env.add_argument(
        "--environment-class",
        default="INTEGRATION",
        choices=("LOCAL", "CI", "INTEGRATION", "EVALUATION", "DEMO"),
    )
    env.add_argument("--hardware-profile")
    env.add_argument(
        "--save", action="store_true", help="also store it in the state directory"
    )
    env.set_defaults(run=cmd_environment)
    run.set_defaults(run=cmd_deploy)
    back = sub.add_parser("rollback")
    back.add_argument("--to", help="a known-good release id; default: the newest one")
    back.add_argument("--environment", default="integration")
    back.add_argument("--profile", default="full")
    back.add_argument(
        "--environment-class",
        default="INTEGRATION",
        choices=("LOCAL", "CI", "INTEGRATION", "EVALUATION", "DEMO"),
    )
    back.add_argument(
        "--hardware-profile", help="accepted HardwareProfile id of this host"
    )
    back.add_argument("--plan", action="store_true", help="check only, change nothing")
    back.add_argument(
        "--checkout",
        help="the host checkout at the target release commit (default: this one)",
    )
    back.add_argument(
        "--cgroup-parent",
        help="run every service of the project in this slice (a HardwareProfile envelope)",
    )
    back.set_defaults(run=cmd_rollback)
    args = parser.parse_args(argv)
    try:
        return int(args.run(args))
    except (
        OSError,
        ValueError,
        KeyError,
        RegistryError,
        ManifestError,
        DeployError,
        RollbackError,
    ) as exc:
        print(f"ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
