from __future__ import annotations

import pytest
from cap_demo_runtime.history_seed import (
    HISTORY_COMPONENT_IDS,
    HISTORY_FAMILY_ID,
    HISTORY_LOT_ID,
    HISTORY_ORDER_ID,
    HISTORY_ROUTE_ID,
    HistoryIdentityConflict,
    ensure_history_identity_seed,
    history_identity_entities,
)
from manufacturing_core.domain import Entity


class Repository:
    def __init__(self) -> None:
        self.entities: dict[tuple[type[Entity], str], Entity] = {}
        self.inserts = 0

    def get(self, model: type[Entity], identity: str) -> Entity | None:
        return self.entities.get((model, identity))

    def insert(self, entity: Entity) -> None:
        self.entities[(type(entity), entity.id)] = entity
        self.inserts += 1


def test_history_seed_inserts_a_complete_canonical_closure_once() -> None:
    repository = Repository()

    ensure_history_identity_seed(repository)
    first_insert_count = repository.inserts
    ensure_history_identity_seed(repository)

    assert repository.inserts == first_insert_count == 7
    entities = history_identity_entities()
    assert any(item.id == HISTORY_FAMILY_ID for item in entities)
    assert any(item.id == HISTORY_ORDER_ID for item in entities)
    assert any(item.id == HISTORY_ROUTE_ID for item in entities)
    assert any(item.id == HISTORY_LOT_ID for item in entities)
    assert {item.id for item in entities if item.id in HISTORY_COMPONENT_IDS} == set(
        HISTORY_COMPONENT_IDS
    )


def test_history_seed_fails_closed_without_rewriting_conflicting_core_identity() -> (
    None
):
    repository = Repository()
    repository.insert(
        history_identity_entities()[0].model_copy(update={"revision": "other-r1"})
    )

    with pytest.raises(
        HistoryIdentityConflict, match="synthetic Core identity conflicts"
    ):
        ensure_history_identity_seed(repository)

    assert (
        repository.entities[
            (type(history_identity_entities()[0]), HISTORY_FAMILY_ID)
        ].revision
        == "other-r1"
    )
