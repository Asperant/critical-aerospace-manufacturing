#!/usr/bin/env python3
"""WP-CICD-004: stale generated clients/contracts are CI-detectable (NFR-REP-005, TEST-REP-CODEGEN).

``ci/generated_artifacts.json`` lists every committed generated artifact with its
generator, sources and a check command that exits non-zero when the committed copy
differs from what the generator produces now.

``registry`` (static): every tracked file whose head carries a generated-file marker
is registered, and every registered artifact, generator and source exists and the
artifact carries the marker - so a new generated file cannot bypass the drift check.

``verify``: runs every registered check command (after ``registry``); a failing
command is a STALE artifact. A command that cannot be started is UNAVAILABLE.

Exit status: 0 clean, 1 unregistered/stale artifact, 2 registry or tool unavailable.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = "ci/generated_artifacts.json"
SCHEMA = "cap.generated-artifacts/v1"
HEAD_LINES = 5
# Header markers of a generated file: an upper-case "GENERATED from/by", the
# conventional "@generated" tag, or a "do not edit" notice.
MARKER = re.compile(r"\bGENERATED (?:from|by)\b|@generated\b|(?i:\bdo not edit\b)")
# Paths whose generated content is not a runtime client/contract: traceability
# projections (checked by cap_trace drift), evidence and documentation text.
EXCLUDED = ("traceability/generated/", "docs/", "evidence/")


@dataclass(frozen=True)
class Artifact:
    path: str
    owner: str
    runtime_required: bool
    generator: str
    sources: tuple[str, ...]
    cwd: str
    command: tuple[str, ...]


class RegistryUnavailable(Exception):
    pass


def load_registry(text: str) -> list[Artifact]:
    try:
        data: Any = json.loads(text)
        if (
            not isinstance(data, dict)
            or cast(dict[str, Any], data).get("schema") != SCHEMA
        ):
            raise ValueError(f"schema must be {SCHEMA}")
        artifacts: list[Artifact] = []
        for raw in cast(list[dict[str, Any]], cast(dict[str, Any], data)["artifacts"]):
            check = cast(dict[str, Any], raw["check"])
            command = tuple(str(part) for part in check["command"])
            if not command or not all(command):
                raise ValueError(f"{raw['path']}: empty check command")
            artifacts.append(
                Artifact(
                    path=str(raw["path"]),
                    owner=str(raw["owner"]),
                    runtime_required=bool(raw["runtime_required"]),
                    generator=str(raw["generator"]),
                    sources=tuple(str(s) for s in raw["sources"]),
                    cwd=str(check["cwd"]),
                    command=command,
                )
            )
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as error:
        raise RegistryUnavailable(f"{REGISTRY}: {error}") from error
    paths = [a.path for a in artifacts]
    if len(paths) != len(set(paths)):
        raise RegistryUnavailable(f"{REGISTRY}: an artifact is listed twice")
    return artifacts


def has_marker(text: str) -> bool:
    return any(MARKER.search(line) for line in text.splitlines()[:HEAD_LINES])


def tracked_files(root: Path) -> list[str]:
    try:
        result = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True
        )
    except (OSError, subprocess.CalledProcessError) as error:
        raise RegistryUnavailable(f"git ls-files failed: {error}") from error
    return [p for p in result.stdout.decode().split("\0") if p]


def registry_problems(
    root: Path, artifacts: Sequence[Artifact], files: Sequence[str]
) -> list[str]:
    problems: list[str] = []
    registered = {a.path for a in artifacts}
    generators = {a.generator for a in artifacts}
    for path in files:
        if path.startswith(EXCLUDED) or path in generators or path == REGISTRY:
            continue
        try:
            head = (root / path).read_text(encoding="utf-8", errors="strict")[:4096]
        except (OSError, UnicodeDecodeError):
            continue  # binary or unreadable: not a generated text client
        if has_marker(head) and path not in registered:
            problems.append(
                f"{path}: carries a generated-file marker but is not in {REGISTRY}"
            )
    tracked = set(files)
    for artifact in artifacts:
        if artifact.path not in tracked:
            problems.append(f"{artifact.path}: registered but not a tracked file")
        elif not has_marker((root / artifact.path).read_text(encoding="utf-8")[:4096]):
            problems.append(
                f"{artifact.path}: registered but carries no generated-file marker"
            )
        if artifact.generator not in tracked:
            problems.append(
                f"{artifact.path}: generator {artifact.generator} is not tracked"
            )
        for source in artifact.sources:
            if source not in tracked and not any(
                f.startswith(source.rstrip("/") + "/") for f in tracked
            ):
                problems.append(f"{artifact.path}: source {source} does not exist")
        if not (root / artifact.cwd).is_dir():
            problems.append(f"{artifact.path}: check cwd {artifact.cwd} does not exist")
    return problems


Runner = Callable[[Sequence[str], Path], "subprocess.CompletedProcess[str]"]


def run(command: Sequence[str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command), cwd=cwd, capture_output=True, text=True, check=False
    )


def verify(
    root: Path, artifacts: Sequence[Artifact], runner: Runner = run
) -> tuple[list[str], list[str]]:
    """Return (stale, unavailable)."""
    stale: list[str] = []
    unavailable: list[str] = []
    for artifact in artifacts:
        try:
            result = runner(artifact.command, root / artifact.cwd)
        except OSError as error:
            unavailable.append(
                f"{artifact.path}: {' '.join(artifact.command)} could not run: {error}"
            )
            continue
        if result.returncode != 0:
            output = (result.stdout + result.stderr).strip().splitlines()[-5:]
            stale.append(
                f"{artifact.path}: STALE ({' '.join(artifact.command)}): {' | '.join(output)}"
            )
        else:
            print(f"current: {artifact.path}")
    return stale, unavailable


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n", 1)[0])
    parser.add_argument("mode", choices=("registry", "verify"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    try:
        artifacts = load_registry((args.root / REGISTRY).read_text(encoding="utf-8"))
        problems = registry_problems(args.root, artifacts, tracked_files(args.root))
    except (RegistryUnavailable, OSError) as error:
        print(f"UNAVAILABLE: {error}", file=sys.stderr)
        return 2
    for problem in problems:
        print(f"PROBLEM {problem}", file=sys.stderr)
    if problems:
        return 1
    if args.mode == "registry":
        print(
            f"generated-artifact registry: {len(artifacts)} artifact(s), 0 unregistered"
        )
        return 0
    stale, unavailable = verify(args.root, artifacts)
    for line in stale + unavailable:
        print(line, file=sys.stderr)
    if unavailable:
        return 2
    if stale:
        return 1
    print(f"generated artifacts: {len(artifacts)} current, 0 stale")
    return 0


if __name__ == "__main__":
    sys.exit(main())
