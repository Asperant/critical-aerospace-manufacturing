#!/usr/bin/env python3
"""Zero test-auth uses in formal runs (WP-SEC-006: FR-SEC-008, NFR-SEC-006).

Two checks, stdlib only:

* ``--compose FILE`` (static): no service of the canonical composition may set
  a test-auth variable. Every runtime service there runs a formal class.
* ``--health FILE|-`` (runtime): the BFF health report of a running formal
  environment must show test-auth disabled with zero uses. ``--evidence OUT``
  writes the ``cap.test-auth-usage/v1`` record of that observation.

Exit 0 when every requested check passes, 1 on a violation, 2 when the input
cannot be read (never a silent pass).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

FORMAL_CLASSES = frozenset({"INTEGRATION", "EVALUATION", "DEMO"})
TEST_AUTH_KEY = re.compile(r"TEST[_-]?AUTH", re.IGNORECASE)
DISABLED_DETAIL = "disabled; uses=0"
USES = re.compile(r"uses=(\d+)")


class Unreadable(Exception):
    pass


def compose_violations(text: str) -> list[str]:
    """Lines of the compose file that set a test-auth variable (any service)."""
    found: list[str] = []
    for number, line in enumerate(text.splitlines(), 1):
        stripped = line.split("#", 1)[0]
        key = stripped.strip().lstrip("- ").split(":", 1)[0].split("=", 1)[0]
        if key and TEST_AUTH_KEY.search(key):
            found.append(
                f"line {number}: {key} sets test-auth in the formal composition"
            )
    return found


def health_result(report: object) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(report, dict):
        raise Unreadable("not a cap.health/v1 report")
    document = cast(dict[str, Any], report)
    if document.get("schema") != "cap.health/v1":
        raise Unreadable("not a cap.health/v1 report")
    raw_checks = document.get("checks")
    items = cast(list[object], raw_checks) if isinstance(raw_checks, list) else []
    checks = [cast(dict[str, Any], c) for c in items if isinstance(c, dict)]
    matching = [c for c in checks if c.get("name") == "test_auth"]
    record: dict[str, Any] = {
        "schema": "cap.test-auth-usage/v1",
        "service": document.get("service"),
        "environment": document.get("environment"),
        "observed_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "test_auth_uses": None,
        "result": "FAIL",
    }
    if len(matching) != 1:
        return record, [
            "health report has no single test_auth check (UNKNOWN is not PASS)"
        ]
    check = matching[0]
    uses = USES.search(str(check.get("detail", "")))
    record["test_auth_uses"] = int(uses.group(1)) if uses else None
    problems: list[str] = []
    if check.get("status") != "READY" or check.get("detail") != DISABLED_DETAIL:
        problems.append(f"test-auth is not disabled: {check.get('detail')!r}")
    if record["test_auth_uses"] != 0:
        problems.append(f"test-auth uses = {record['test_auth_uses']}, required 0")
    if not problems:
        record["result"] = "PASS"
    return record, problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Zero test-auth uses in formal runs")
    parser.add_argument("--compose", type=Path)
    parser.add_argument("--health", help="health report JSON file, or - for stdin")
    parser.add_argument("--evidence", type=Path)
    args = parser.parse_args(argv)
    if args.compose is None and args.health is None:
        parser.error("give --compose and/or --health")
    problems: list[str] = []
    try:
        if args.compose is not None:
            problems += compose_violations(args.compose.read_text("utf-8"))
            print(f"test-auth compose check: {args.compose}")
        if args.health is not None:
            raw = (
                sys.stdin.read()
                if args.health == "-"
                else Path(args.health).read_text()
            )
            try:
                report = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise Unreadable(f"health report is not JSON: {exc}") from exc
            record, found = health_result(report)
            problems += found
            print(
                f"test-auth runtime check: {record['service']} in {record['environment']}: "
                f"uses={record['test_auth_uses']} {record['result']}"
            )
            evidence = cast(Path | None, args.evidence)
            if evidence is not None:
                evidence.write_text(json.dumps(record, indent=2) + "\n", "utf-8")
    except (OSError, Unreadable) as exc:
        print(f"test-auth check UNREADABLE: {exc}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"VIOLATION: {problem}", file=sys.stderr)
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
