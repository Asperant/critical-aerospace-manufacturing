"""TEST-DR-003-001: the RecoveryDependencyGraph stays complete and sound."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import check_recovery_graph as crg  # noqa: E402

REPO = crg.REPO
GRAPH: dict[str, Any] = json.loads(crg.GRAPH.read_text("utf-8"))
INVENTORY = crg.composition_inventory(
    crg.COMPOSE.read_text("utf-8"), crg.CONVENTIONS.read_text("utf-8")
)


def store(graph: dict[str, Any], sid: str) -> dict[str, Any]:
    return next(s for s in graph["stores"] if s["id"] == sid)


def test_the_repository_graph_is_sound() -> None:
    assert crg.graph_problems(GRAPH, INVENTORY, REPO) == []
    assert crg.main([]) == 0


def test_the_inventory_comes_from_the_composition() -> None:
    assert {
        "postgres:cap",
        "postgres:temporal",
        "postgres:temporal_visibility",
        "postgres:mlflow",
        "volume:postgres-data",
        "volume:qdrant-data",
        "volume:nats-data",
        "bucket:cap-artifacts-rc-b",
        "bucket:cap-mlflow-artifacts",
    } <= INVENTORY


def test_an_unclassified_new_volume_is_refused() -> None:
    assert any(
        "volume:new-cache" in p
        for p in crg.graph_problems(GRAPH, INVENTORY | {"volume:new-cache"}, REPO)
    )


def test_a_store_classified_twice_is_refused() -> None:
    graph = copy.deepcopy(GRAPH)
    graph["stores"].append(copy.deepcopy(store(graph, "volume:qdrant-data")))
    assert any(
        "more than once" in p for p in crg.graph_problems(graph, INVENTORY, REPO)
    )


def test_derived_from_derived_rebuild_is_refused() -> None:
    graph = copy.deepcopy(GRAPH)
    store(graph, "volume:qdrant-data")["rebuild"]["sources"] = ["projection:twin"]
    assert any(
        "derived state is rebuilt only from canonical" in p
        for p in crg.graph_problems(graph, INVENTORY, REPO)
    )


def test_a_rebuild_from_an_unknown_store_is_refused() -> None:
    graph = copy.deepcopy(GRAPH)
    store(graph, "projection:twin")["rebuild"]["sources"] = ["postgres:elsewhere"]
    assert any(
        "not in the graph" in p for p in crg.graph_problems(graph, INVENTORY, REPO)
    )


@pytest.mark.parametrize(
    ("sid", "field"),
    [
        ("postgres:cap", "backup"),
        ("projection:twin", "rebuild"),
        ("volume:ingress-data", "loss_accepted"),
        ("volume:seaweedfs-data", "covered_by"),
    ],
)
def test_every_class_must_say_how_it_is_recovered(sid: str, field: str) -> None:
    graph = copy.deepcopy(GRAPH)
    del store(graph, sid)[field]
    assert crg.graph_problems(graph, INVENTORY, REPO)


def test_a_missing_procedure_path_is_refused() -> None:
    graph = copy.deepcopy(GRAPH)
    store(graph, "projection:twin")["rebuild"]["ref"] = "tools/nowhere/rebuild.py"
    assert any(
        "does not exist" in p for p in crg.graph_problems(graph, INVENTORY, REPO)
    )


def test_an_unknown_class_is_refused() -> None:
    graph = copy.deepcopy(GRAPH)
    store(graph, "volume:nats-data")["class"] = "RC-E"
    assert crg.graph_problems(graph, INVENTORY, REPO)


def test_unreadable_inputs_exit_2(tmp_path: Path) -> None:
    broken = tmp_path / "graph.json"
    broken.write_text("{")
    assert crg.main(["--graph", str(broken)]) == 2
    compose = tmp_path / "compose.yaml"
    compose.write_text("services: {}\n")
    assert crg.main(["--compose", str(compose)]) == 2
