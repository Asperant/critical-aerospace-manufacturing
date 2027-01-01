#!/usr/bin/env python3
"""WP-CICD-004: dependency and image pins of the runtime (NFR-REP-006, TEST-REP-LOCKS).

``pins`` checks the repository statically:

* every compose ``image:`` and Dockerfile ``FROM`` names a sha256 digest or an
  explicit version tag (at least ``major.minor``); ``latest`` and other floating
  tags are refused;
* every ``pip install`` in a Dockerfile installs either from a hashed lock
  (``--require-hashes``) or in-repo paths only with ``--no-deps``;
* JavaScript dependencies are installed with ``npm ci``, never ``npm install``;
* every GitHub Actions ``uses:`` names a full 40-hex commit SHA (a tag can be
  moved), a local ``./`` action, or a ``docker://`` image pinned by digest;
* the committed lockfiles exist and every runtime image lock line is an exact
  ``==`` pin carrying at least one sha256 hash.

``locks --check`` re-resolves each runtime image lock with ``uv pip compile``,
preferring the committed pins, and fails when the result differs: a lock that
no longer satisfies its inputs' declared ranges is stale. ``locks --write``
rewrites them. Exit status: 0 clean, 1 violation, 2 tool/input unavailable.
"""

from __future__ import annotations

import argparse
import difflib
import re
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import yaml

ROOT = Path(__file__).resolve().parents[2]

LOCKFILES = ("ci/uv.lock", "services/command-center-web/package-lock.json")


@dataclass(frozen=True)
class RuntimeLock:
    name: str
    requirements_in: str
    lock: str
    python_version: str
    in_repo_packages: tuple[str, ...] = ()
    only_binary: bool = False


RUNTIME_LOCKS = (
    RuntimeLock(
        name="demo-runtime",
        requirements_in="infra/compose/demo-runtime/requirements.in",
        lock="infra/compose/demo-runtime/requirements.lock",
        python_version="3.13",  # FROM python:3.13.x-slim
        in_repo_packages=(
            "cap-contracts",
            "cap-authority-policy",
            "cap-event-consumer",
            "cap-artifacts",
            "cap-observability",
            "manufacturing-core",
            "manufacturing-simulator",
            "manufacturing-scheduler",
            "vision-service",
            "operational-twin",
            "operations-bff",
            "cap-service-auth",
            "cap-scheduler-store",
            "cap-approval-audit",
            "cap-approval-binding",
            "cap-analysis-package",
            "cap-demo-runtime",
        ),
    ),
    RuntimeLock(
        name="mlflow",
        requirements_in="infra/compose/mlflow/requirements.in",
        lock="infra/compose/mlflow/requirements.lock",
        python_version="3.11",  # FROM python:3.11.x-slim (the CPython line of the upstream MLflow images)
        only_binary=True,
    ),
)

FLOATING_TAGS = frozenset(
    {"latest", "stable", "edge", "main", "master", "nightly", "lts"}
)
VERSION_TAG = re.compile(r"\d+\.\d+")
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
PIN_LINE = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?==\S+")
HASH = re.compile(r"--hash=sha256:[0-9a-f]{64}")
USES = re.compile(r"^\s*(?:-\s*)?uses:\s*['\"]?([^'\"\s#]+)")
ACTION_SHA = re.compile(r"^[\w.-]+/[\w./-]+@[0-9a-f]{40}$")


@dataclass(frozen=True)
class Violation:
    path: str
    line: int
    rule: str
    detail: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: {self.rule}: {self.detail}"


def image_problem(reference: str) -> str | None:
    """Why ``reference`` is not a pinned image identity, or None when it is."""
    if DIGEST.search(reference):
        return None
    name, _, tag = reference.rpartition(":")
    if not name or "/" in tag:
        return "no tag (an implicit latest)"
    if tag in FLOATING_TAGS:
        return f"floating tag {tag!r}"
    if not VERSION_TAG.search(tag):
        return f"tag {tag!r} is not a major.minor version"
    return None


def _logical_lines(text: str) -> Iterator[tuple[int, str]]:
    """Dockerfile instructions with backslash continuations joined."""
    start, parts = 0, list[str]()
    for number, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if not parts and (not stripped or stripped.startswith("#")):
            continue
        if not parts:
            start = number
        if stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            parts.append(stripped[:-1])
            continue
        parts.append(stripped)
        yield start, " ".join(parts)
        parts = []
    if parts:
        yield start, " ".join(parts)


def _pip_problem(segment: str) -> str | None:
    words = segment.split()
    try:
        at = words.index("install")
    except ValueError:
        return None
    args = words[at + 1 :]
    if "--require-hashes" in args:
        return None
    targets = [a for a in args if not a.startswith("-")]
    if (
        "--no-deps" in args
        and targets
        and all(t.startswith(("/", ".")) for t in targets)
    ):
        return None
    return "pip install neither --require-hashes from a lock nor --no-deps of in-repo paths"


def dockerfile_violations(path: str, text: str) -> list[Violation]:
    found: list[Violation] = []
    stages: set[str] = set()
    for number, line in _logical_lines(text):
        keyword, _, rest = line.partition(" ")
        keyword = keyword.upper()
        if keyword == "FROM":
            words = [w for w in rest.split() if not w.startswith("--")]
            if not words:
                continue
            image = words[0]
            if len(words) >= 3 and words[1].upper() == "AS":
                stages.add(words[2])
            if image in stages or image == "scratch":
                continue
            problem = image_problem(image)
            if problem:
                found.append(
                    Violation(
                        path, number, "unpinned-base-image", f"{image}: {problem}"
                    )
                )
        elif keyword == "RUN":
            for segment in re.split(r"&&|;|\|\|", rest):
                if re.search(r"\bpip3?\s+install\b", segment):
                    problem = _pip_problem(segment)
                    if problem:
                        found.append(
                            Violation(path, number, "unlocked-pip-install", problem)
                        )
                if re.search(r"\bnpm\s+(install|i)\b", segment) or re.search(
                    r"\byarn\s+add\b", segment
                ):
                    found.append(
                        Violation(
                            path,
                            number,
                            "unlocked-npm-install",
                            "use `npm ci` from package-lock.json",
                        )
                    )
    return found


def compose_violations(path: str, text: str) -> list[Violation]:
    document = cast(object, yaml.safe_load(text))
    services = (
        cast(dict[str, object], document).get("services")
        if isinstance(document, dict)
        else None
    )
    if not isinstance(services, dict):
        return []
    lines = text.splitlines()
    found: list[Violation] = []
    for name, raw in cast(dict[str, object], services).items():
        service = cast(dict[str, object], raw) if isinstance(raw, dict) else {}
        image = service.get("image")
        number = next(
            (i for i, line in enumerate(lines, 1) if line.strip() == f"{name}:"), 0
        )
        if not isinstance(image, str):
            if "build" not in service:
                found.append(
                    Violation(
                        path, number, "missing-image", f"service {name} names no image"
                    )
                )
            continue
        problem = image_problem(image)
        if problem:
            found.append(
                Violation(
                    path,
                    number,
                    "unpinned-compose-image",
                    f"{name}: {image}: {problem}",
                )
            )
    return found


def workflow_violations(path: str, text: str) -> list[Violation]:
    """Every action reference is immutable: a commit SHA, local, or a digest."""
    found: list[Violation] = []
    for number, line in enumerate(text.splitlines(), 1):
        match = USES.match(line)
        if not match:
            continue
        action = match.group(1)
        if action.startswith("./") or ACTION_SHA.match(action):
            continue
        if action.startswith("docker://") and DIGEST.search(action):
            continue
        found.append(
            Violation(
                path, number, "unpinned-action", f"{action}: not pinned to a commit SHA"
            )
        )
    return found


def lock_violations(path: str, text: str) -> list[Violation]:
    """Every requirement in a runtime lock is an exact pin with a sha256 hash."""
    found: list[Violation] = []
    requirement: tuple[int, str] | None = None
    hashed = False

    def close() -> None:
        if requirement and not hashed:
            found.append(
                Violation(path, requirement[0], "unhashed-lock-entry", requirement[1])
            )

    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if raw[:1].isspace() or line.startswith("--hash"):
            hashed = hashed or bool(HASH.search(line))
            continue
        close()
        head = line.rstrip("\\").strip()
        if not PIN_LINE.match(head):
            found.append(Violation(path, number, "unpinned-lock-entry", head))
            requirement, hashed = None, True
            continue
        requirement, hashed = (number, head), bool(HASH.search(line))
    close()
    return found


def check_pins(root: Path) -> list[Violation]:
    found: list[Violation] = []
    for relative in LOCKFILES + tuple(lock.lock for lock in RUNTIME_LOCKS):
        if not (root / relative).is_file():
            found.append(
                Violation(
                    relative, 0, "missing-lockfile", "committed lockfile is absent"
                )
            )
    for lock in RUNTIME_LOCKS:
        path = root / lock.lock
        if path.is_file():
            found += lock_violations(lock.lock, path.read_text(encoding="utf-8"))
    tracked = (
        subprocess.run(
            ["git", "-C", str(root), "ls-files", "-z"], check=True, capture_output=True
        )
        .stdout.decode()
        .split("\0")
    )
    for relative in sorted(p for p in tracked if p):
        name = Path(relative).name
        path = root / relative
        if not path.is_file():
            continue
        if name == "Dockerfile" or name.startswith("Dockerfile."):
            found += dockerfile_violations(relative, path.read_text(encoding="utf-8"))
        elif relative.startswith(".github/workflows/") and name.endswith(
            (".yml", ".yaml")
        ):
            found += workflow_violations(relative, path.read_text(encoding="utf-8"))
        elif re.fullmatch(r"(docker-)?compose(\.[\w-]+)?\.ya?ml", name):
            found += compose_violations(relative, path.read_text(encoding="utf-8"))
    return found


Runner = Callable[[Sequence[str]], "subprocess.CompletedProcess[str]"]


def _run(command: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        list(command), cwd=ROOT, capture_output=True, text=True, check=False
    )


def compile_command(lock: RuntimeLock, output: Path, uv: str = "uv") -> list[str]:
    command = [
        uv, "pip", "compile", lock.requirements_in,
        "--python-version", lock.python_version,
        "--python-platform", "x86_64-manylinux_2_28",
        "--no-python-downloads", "--generate-hashes", "--no-header",
        "--output-file", str(output),
    ]  # fmt: skip
    if lock.only_binary:
        command += ["--only-binary", ":all:"]
    for package in lock.in_repo_packages:
        command += ["--no-emit-package", package]
    return command


def check_locks(
    root: Path, write: bool, run: Runner = _run, uv: str = "uv"
) -> tuple[int, list[str]]:
    messages: list[str] = []
    stale = False
    for lock in RUNTIME_LOCKS:
        committed = root / lock.lock
        with tempfile.TemporaryDirectory() as scratch:
            output = Path(scratch) / "requirements.lock"
            if committed.is_file():
                shutil.copyfile(
                    committed, output
                )  # uv keeps the committed pins as preferences
            result = run(compile_command(lock, output, uv))
            if result.returncode != 0:
                messages.append(
                    f"{lock.name}: uv pip compile failed:\n{result.stderr.strip()}"
                )
                return 2, messages
            fresh = output.read_text(encoding="utf-8")
        current = committed.read_text(encoding="utf-8") if committed.is_file() else ""
        if fresh == current:
            messages.append(f"{lock.name}: {lock.lock} is current")
        elif write:
            committed.write_text(fresh, encoding="utf-8")
            messages.append(f"{lock.name}: rewrote {lock.lock}")
        else:
            stale = True
            diff = difflib.unified_diff(
                current.splitlines(),
                fresh.splitlines(),
                lock.lock,
                "re-resolved",
                lineterm="",
                n=0,
            )
            shown = [d for d in diff if not d.lstrip("+- ").startswith("--hash")][:40]
            messages.append(f"{lock.name}: {lock.lock} is stale\n" + "\n".join(shown))
    return (1 if stale else 0), messages


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    sub = parser.add_subparsers(dest="mode", required=True)
    sub.add_parser("pins", help="static pin/lock policy over the tracked tree")
    locks = sub.add_parser("locks", help="runtime image locks are current")
    group = locks.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    args = parser.parse_args(argv)
    if cast(str, args.mode) == "pins":
        violations = check_pins(ROOT)
        for violation in violations:
            print(violation)
        print(f"supply-chain pins: {len(violations)} violation(s)")
        return 1 if violations else 0
    uv = shutil.which("uv")
    if uv is None:
        print("uv is not on PATH", file=sys.stderr)
        return 2
    status, messages = check_locks(ROOT, write=cast(bool, args.write), uv=uv)
    for message in messages:
        print(message)
    return status


if __name__ == "__main__":
    raise SystemExit(main())
