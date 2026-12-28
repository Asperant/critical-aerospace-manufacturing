#!/usr/bin/env python3
"""WP-OBJ-002: scheduled retention run (ADR-0015, NFR-RES-006, NFR-RES-004).

Run daily by the ``cap-retention`` systemd user timer of the platform operator:

1. ``python -m cap_artifacts expire`` deletes RC-D artifact versions unchanged for
   the policy's RC-D days (tombstones are kept; RC-B/RC-C are never expired);
2. ``retention.py usage --otlp`` measures every class against its quota and
   exports the cap.storage.* gauges;
3. ``retention.py headroom`` checks the 20% free persistent capacity.

``--dry-run`` only lists the RC-D versions that would expire (nothing is deleted).

The writer identity and DSN come from ``infra/compose/stack.sh env`` and are passed
only through the child environment; nothing is printed. Every step runs even when
an earlier one fails, and the exit status is the worst step status
(0 PASS, 1 findings, 2 input unavailable), so the unit fails visibly.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STACK = "infra/compose/stack.sh"
POLICY = "infra/retention/policy.json"

Runner = Callable[[Sequence[str], Mapping[str, str]], int]


def parse_env(text: str) -> dict[str, str]:
    """``KEY=VALUE`` lines of ``stack.sh env``; comments and blanks are ignored."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.split("  #", 1)[0].strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def rc_d_days(policy: Mapping[str, object]) -> int:
    """The RC-D expiry age the policy records (the ADR-0015 value, not a default)."""
    classes = policy.get("classes")
    for cls in classes if isinstance(classes, list) else []:
        if (
            isinstance(cls, dict)
            and cls.get("kind") == "EXPIRE"
            and cls.get("store", {}).get("bucket") == "cap-artifacts-rc-d"
        ):
            days = cls.get("limit", {}).get("days")
            if isinstance(days, int) and not isinstance(days, bool) and days >= 1:
                return days
    raise ValueError(
        "policy has no EXPIRE limit in days for the cap-artifacts-rc-d bucket"
    )


def child_env(stack: Mapping[str, str], base: Mapping[str, str]) -> dict[str, str]:
    env = dict(base)
    for key in (
        "CAP_S3_ENDPOINT",
        "CAP_S3_ACCESS_KEY",
        "CAP_S3_SECRET_KEY",
        "CAP_PG_DSN",
    ):
        if not stack.get(key):
            raise ValueError(f"stack.sh env did not provide {key}")
        env[key] = stack[key]
    env.setdefault("CAP_ARTIFACT_REGISTRY_DSN", stack["CAP_PG_DSN"])
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "packages/artifacts/src"), str(ROOT / "packages/observability/src")]
    )
    return env


def steps(days: int, dry_run: bool = False) -> list[tuple[str, list[str]]]:
    python = sys.executable
    tool = str(ROOT / "tools/retention/retention.py")
    expire = [python, "-m", "cap_artifacts", "expire", "--days", str(days)]
    return [
        ("expire", expire + (["--dry-run"] if dry_run else [])),
        ("usage", [python, tool, "usage", "--otlp"]),
        ("headroom", [python, tool, "headroom"]),
    ]


def run_all(
    env: Mapping[str, str], days: int, runner: Runner, dry_run: bool = False
) -> int:
    worst = 0
    for name, command in steps(days, dry_run):
        status = runner(command, env)
        print(f"retention step {name}: exit {status}", flush=True)
        worst = max(worst, status if status in (0, 1) else 2)
    return worst


def _subprocess_runner(command: Sequence[str], env: Mapping[str, str]) -> int:
    return subprocess.run(
        list(command), env=dict(env), cwd=ROOT, check=False
    ).returncode


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args not in ([], ["--dry-run"]):
        print("usage: scheduled.py [--dry-run]", file=sys.stderr)
        return 2
    try:
        policy = json.loads((ROOT / POLICY).read_text(encoding="utf-8"))
        days = rc_d_days(policy)
        out = subprocess.run(
            ["bash", str(ROOT / STACK), "env"], cwd=ROOT, check=True,
            capture_output=True, text=True,
        ).stdout  # fmt: skip
        env = child_env(parse_env(out), os.environ)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        # The message never contains stack output (credentials).
        print(f"retention schedule unavailable: {type(error).__name__}: "
              f"{error if isinstance(error, ValueError) else 'see unit log'}", file=sys.stderr)  # fmt: skip
        return 2
    return run_all(env, days, _subprocess_runner, dry_run=bool(args))


if __name__ == "__main__":
    sys.exit(main())
