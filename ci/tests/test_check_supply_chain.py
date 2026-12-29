"""WP-CICD-004: runtime dependency and image pin policy (TEST-REP-LOCKS, NFR-REP-006)."""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import pytest
from check_supply_chain import (
    RUNTIME_LOCKS,
    check_locks,
    check_pins,
    compose_violations,
    dockerfile_violations,
    image_problem,
    lock_violations,
    workflow_violations,
)

ROOT = Path(__file__).resolve().parents[2]
HASH = "--hash=sha256:" + "ab" * 32


@pytest.mark.parametrize(
    "reference",
    [
        "postgres:18.6-alpine",
        "quay.io/keycloak/keycloak:26.0.5",
        "qdrant/qdrant:v1.19.2",
        "localhost:5000/cap/demo:0.1.0",
        "ghcr.io/x/y@sha256:" + "0" * 64,
        "ghcr.io/x/y:latest@sha256:" + "0" * 64,
    ],
)
def test_pinned_images_are_accepted(reference: str) -> None:
    assert image_problem(reference) is None


@pytest.mark.parametrize(
    ("reference", "reason"),
    [
        ("postgres", "no tag"),
        ("localhost:5000/cap/demo", "no tag"),
        ("postgres:latest", "floating"),
        ("node:lts", "floating"),
        ("node:24", "major.minor"),
        ("python:slim", "major.minor"),
    ],
)
def test_floating_images_are_refused(reference: str, reason: str) -> None:
    problem = image_problem(reference)
    assert problem is not None and reason in problem


def test_dockerfile_base_images_and_stages() -> None:
    text = "FROM node:24.15.0-alpine AS build\nRUN npm ci\nFROM build\nFROM nginx:latest\nFROM scratch\n"
    found = dockerfile_violations("Dockerfile", text)
    assert [(v.line, v.rule) for v in found] == [(4, "unpinned-base-image")]


@pytest.mark.parametrize(
    "run",
    [
        "RUN pip install --no-cache-dir --require-hashes -r /app/requirements.lock",
        "RUN pip install --no-deps --no-build-isolation /app/packages/a ./b",
        "RUN pip install --require-hashes -r r.lock \\\n    && pip install --no-deps /app/x && pip check",
    ],
)
def test_locked_pip_installs_pass(run: str) -> None:
    assert (
        dockerfile_violations("Dockerfile", "FROM python:3.13.7-slim\n" + run + "\n")
        == []
    )


@pytest.mark.parametrize(
    "run",
    [
        "RUN pip install fastapi",
        "RUN pip install --no-cache-dir \\\n    psycopg2-binary==2.9.13 \\\n    boto3==1.43.108",
        "RUN pip install --no-deps /app/x requests",
        "RUN true && pip3 install -r requirements.txt",
    ],
)
def test_unlocked_pip_installs_fail(run: str) -> None:
    found = dockerfile_violations(
        "Dockerfile", "FROM python:3.13.7-slim\n" + run + "\n"
    )
    assert [(v.line, v.rule) for v in found] == [(2, "unlocked-pip-install")]


@pytest.mark.parametrize(
    "run", ["RUN npm install", "RUN npm i left-pad", "RUN yarn add left-pad"]
)
def test_npm_install_fails(run: str) -> None:
    found = dockerfile_violations(
        "Dockerfile", "FROM node:24.15.0-alpine\n" + run + "\n"
    )
    assert [v.rule for v in found] == ["unlocked-npm-install"]


def test_compose_images() -> None:
    text = (
        "services:\n"
        "  db:\n    image: postgres:18.6-alpine\n"
        "  cache:\n    image: valkey/valkey\n"
        "  app:\n    build: .\n"
        "  bare:\n    command: x\n"
    )
    found = compose_violations("compose.yaml", text)
    assert [(v.line, v.rule) for v in found] == [
        (4, "unpinned-compose-image"),
        (8, "missing-image"),
    ]


def test_workflow_actions_must_be_commit_pinned() -> None:
    sha = "11d5960a326750d5838078e36cf38b85af677262"
    text = (
        f"      - uses: actions/checkout@{sha} # v4\n"
        "      - uses: actions/setup-node@v4\n"
        "        uses: ./.github/actions/local\n"
        f"      - uses: 'docker/login-action@{sha}'\n"
        "      - uses: docker://alpine:3.20\n"
        "      - uses: docker://alpine@sha256:" + "0" * 64 + "\n"
        "      - uses: owner/repo/path@main\n"
    )
    found = workflow_violations("ci.yml", text)
    assert [(v.line, v.rule) for v in found] == [
        (2, "unpinned-action"),
        (5, "unpinned-action"),
        (7, "unpinned-action"),
    ]


def test_lock_entries_must_be_hashed_exact_pins() -> None:
    text = (
        f"good==1.0 \\\n    {HASH}\n    # via x\n"
        "nohash==2.0\n    # via y\n"
        f"ranged>=1 \\\n    {HASH}\n"
        f"extra[a]==3.0 {HASH}\n"
    )
    found = lock_violations("requirements.lock", text)
    assert [(v.line, v.rule) for v in found] == [
        (4, "unhashed-lock-entry"),
        (6, "unpinned-lock-entry"),
    ]


def test_repository_satisfies_the_pin_policy() -> None:
    assert [str(v) for v in check_pins(ROOT)] == []


class Recorder:
    def __init__(self, emit: str, returncode: int = 0) -> None:
        self.emit, self.returncode, self.commands = emit, returncode, list[list[str]]()

    def __call__(self, command: Sequence[str]) -> subprocess.CompletedProcess[str]:
        self.commands.append(list(command))
        output = Path(command[command.index("--output-file") + 1])
        if self.returncode == 0:
            output.write_text(self.emit.replace("{name}", command[3]), encoding="utf-8")
        return subprocess.CompletedProcess(
            command, self.returncode, "", "resolver error"
        )


def _tree(tmp_path: Path, content: str) -> None:
    for lock in RUNTIME_LOCKS:
        path = tmp_path / lock.lock
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            content.replace("{name}", lock.requirements_in), encoding="utf-8"
        )


def test_current_locks_pass_and_keep_committed_pins_as_preferences(
    tmp_path: Path,
) -> None:
    _tree(tmp_path, "# {name}\n")
    run = Recorder("# {name}\n")
    status, messages = check_locks(tmp_path, write=False, run=run)
    assert status == 0 and all("is current" in m for m in messages)
    demo = next(c for c in run.commands if "demo-runtime" in c[3])
    assert demo[demo.index("--python-version") + 1] == "3.13"
    assert "--no-python-downloads" in demo and "--generate-hashes" in demo
    assert (
        "cap-demo-runtime" in demo
        and "cap-analysis-package" in demo
        and "--only-binary" not in demo
    )
    mlflow = next(c for c in run.commands if "mlflow" in c[3])
    assert (
        mlflow[mlflow.index("--python-version") + 1] == "3.11"
        and "--only-binary" in mlflow
    )


def test_stale_lock_fails_and_write_repairs(tmp_path: Path) -> None:
    _tree(tmp_path, "old==1.0\n")
    status, messages = check_locks(tmp_path, write=False, run=Recorder("new==2.0\n"))
    assert status == 1 and "is stale" in messages[0] and "+new==2.0" in messages[0]
    status, _ = check_locks(tmp_path, write=True, run=Recorder("new==2.0\n"))
    assert status == 0
    assert (tmp_path / RUNTIME_LOCKS[0].lock).read_text(
        encoding="utf-8"
    ) == "new==2.0\n"


def test_resolver_failure_is_unavailable_not_pass(tmp_path: Path) -> None:
    _tree(tmp_path, "x==1\n")
    status, messages = check_locks(
        tmp_path, write=False, run=Recorder("", returncode=1)
    )
    assert status == 2 and "resolver error" in messages[0]
