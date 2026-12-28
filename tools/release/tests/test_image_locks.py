"""WP-PLAT-005 / NFR-REP-007 (TEST-REP-LOCKS): formal deployments start no mutable image."""

from __future__ import annotations

from pathlib import Path

from cap_release.registry import check_image_locks, check_registry, load_registry

DIGEST = "sha256:" + "b" * 64


def compose(root: Path, extra: str) -> None:
    (root / "infra/compose/compose.yaml").write_text(
        "services:\n  mlflow:\n    image: x\n  mlflow-init:\n    image: x\n" + extra
    )


def test_the_repository_compose_has_no_mutable_image(repo: Path) -> None:
    assert check_image_locks(repo, load_registry(repo)) == []


def test_released_services_are_pinned_at_deploy_and_need_no_digest(tiny: Path) -> None:
    assert check_image_locks(tiny, load_registry(tiny)) == []


def test_a_third_party_service_must_name_a_digest(tiny: Path) -> None:
    compose(tiny, f"  postgres:\n    image: postgres:18.6-alpine@{DIGEST}\n")
    assert check_image_locks(tiny, load_registry(tiny)) == []
    compose(tiny, "  postgres:\n    image: postgres:18.6-alpine\n")
    (problem,) = check_image_locks(tiny, load_registry(tiny))
    assert "postgres" in problem and "mutable tag" in problem
    assert problem in check_registry(tiny)


def test_an_unreleased_service_reusing_a_built_image_is_a_mutable_tag(
    tiny: Path,
) -> None:
    compose(
        tiny, "  worker:\n    image: cap-platform/demo-runtime:0.1.0\n    build: .\n"
    )
    (problem,) = check_image_locks(tiny, load_registry(tiny))
    assert "worker" in problem


def test_a_service_without_image_is_reported(tiny: Path) -> None:
    compose(tiny, "  builder:\n    build: .\n")
    (problem,) = check_image_locks(tiny, load_registry(tiny))
    assert "no released or pinned image" in problem
