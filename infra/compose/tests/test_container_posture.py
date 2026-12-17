"""WP-SEC-002: container posture of the definition and of the live checker (no Docker)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any

import pytest
import yaml

HERE = Path(__file__).resolve().parents[1]
_spec = importlib.util.spec_from_file_location("posture", HERE / "posture.py")
assert _spec and _spec.loader
posture = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(posture)

SERVICES: dict[str, Any] = yaml.safe_load((HERE / "compose.yaml").read_text("utf-8"))[
    "services"
]
OWN_IMAGES = {
    "infra/compose/demo-runtime/Dockerfile",
    "services/command-center-web/Dockerfile",
    "infra/compose/mlflow/Dockerfile",
}


def test_the_definition_has_no_posture_violation() -> None:
    assert posture.declared(SERVICES) == []


def test_root_exceptions_and_capabilities_name_real_services() -> None:
    assert set(posture.ROOT_SERVICES) <= set(SERVICES)
    assert set(posture.ALLOWED_CAPABILITIES) <= set(SERVICES)


@pytest.mark.parametrize("path", sorted(OWN_IMAGES))
def test_images_built_here_end_as_a_non_root_user(path: str) -> None:
    lines = (HERE.parents[1] / path).read_text("utf-8").splitlines()
    users = [line.split(None, 1)[1] for line in lines if line.startswith("USER ")]
    assert users, f"{path}: no USER instruction"
    assert not posture.is_root(users[-1]), f"{path}: final USER is root"


def _svc(**overrides: Any) -> dict[str, Any]:
    base = {
        "user": "1000:1000",
        "cap_drop": ["ALL"],
        "security_opt": ["no-new-privileges:true"],
    }
    return base | overrides


@pytest.mark.parametrize(
    ("svc", "expected"),
    [
        (_svc(user=None), "runs as root"),
        (_svc(user="root"), "runs as root"),
        (_svc(user="0:0"), "runs as root"),
        (_svc(privileged=True), "privileged"),
        (_svc(cap_drop=[]), "capabilities not dropped"),
        (_svc(cap_add=["NET_ADMIN"]), "unexpected capabilities"),
        (_svc(security_opt=[]), "no-new-privileges"),
    ],
)
def test_each_weakening_is_reported(svc: dict[str, Any], expected: str) -> None:
    found = posture.declared({"demo-core": svc})
    assert len(found) == 1 and expected in found[0], found


def test_a_root_exception_must_still_drop_everything_it_does_not_need() -> None:
    assert posture.declared({"nats": _svc(user=None)}) == []
    found = posture.declared({"nats": _svc(user=None, cap_add=["DAC_READ_SEARCH"])})
    assert any("unexpected capabilities" in f for f in found)
    assert any("root exception" in f for f in posture.declared({"nats": _svc()}))


def _inspect(service: str, **host: Any) -> dict[str, Any]:
    return {
        "Name": f"/cap-platform-{service}-1",
        "Config": {
            "User": host.pop("User", "10001:10001"),
            "Labels": {"com.docker.compose.service": service},
        },
        "HostConfig": {
            "Privileged": False,
            "CapDrop": ["ALL"],
            "CapAdd": None,
            "SecurityOpt": ["no-new-privileges:true"],
        }
        | host,
    }


def test_live_check_accepts_a_hardened_stack() -> None:
    rows, found = posture.running(
        [
            _inspect("demo-bff"),
            _inspect("seaweedfs", User="", CapAdd=["CAP_DAC_READ_SEARCH"]),
        ]
    )
    assert found == [] and len(rows) == 2


def test_live_check_reports_a_container_started_without_the_definition() -> None:
    rows, found = posture.running(
        [
            _inspect("demo-bff", User="", CapDrop=None, SecurityOpt=None),
            {"Name": "/stray"},
        ]
    )
    assert len(rows) == 1
    assert {f.split(":", 1)[1].strip().split(" ")[0] for f in found} >= {
        "runs",
        "capabilities",
        "no-new-privileges:true",
        "not",
    }
