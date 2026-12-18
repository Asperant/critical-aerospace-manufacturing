"""ActionCatalog: the closed set of actions Automation may hand to Core (FR-AUTO-012).

An entry exists only where both facts are published: the action has a policy
classification in ``HITL-AUTHORITY`` (``cap_authority_policy``) and Core has a typed
``core.operational-command.v1`` command for it. The catalog carries no risk level,
approval rule or permission of its own: those stay with the policy and with Core, so
there is no second source of truth to drift. The catalog is fixed at construction;
nothing adds, replaces or removes an entry afterwards.

Not catalogued, on purpose: policy actions that have no Core v1 command yet. The
DispatchLot entry is included only with the exact v1 policy classification approved
by CHG-086; its policy default remains denied.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class CatalogEntry:
    """One executable action: its policy identity and the Core command that carries it."""

    action_id: str
    action_version: int
    command_type: str
    command_version: int

    def well_formed(self) -> bool:
        return (
            isinstance(self.action_id, str)
            and bool(self.action_id.strip())
            and self.action_id == self.action_id.strip()
            and isinstance(self.command_type, str)
            and bool(self.command_type.strip())
            and self.command_type == self.command_type.strip()
            and type(self.action_version) is int
            and self.action_version >= 1
            and type(self.command_version) is int
            and self.command_version >= 1
        )


class ActionCatalog:
    """A read-only, closed mapping from action and Core command to one entry."""

    __slots__ = ("_by_action", "_by_command")
    _by_action: Mapping[str, CatalogEntry]
    _by_command: Mapping[tuple[str, int], CatalogEntry]

    def __init__(self, entries: Iterable[CatalogEntry]) -> None:
        by_action: dict[str, CatalogEntry] = {}
        by_command: dict[tuple[str, int], CatalogEntry] = {}
        for entry in entries:
            if not isinstance(entry, CatalogEntry) or not entry.well_formed():
                raise ValueError("ACTION_CATALOG_ENTRY_INVALID")
            key = (entry.command_type, entry.command_version)
            if entry.action_id in by_action or key in by_command:
                raise ValueError("ACTION_CATALOG_ENTRY_DUPLICATE")
            by_action[entry.action_id] = entry
            by_command[key] = entry
        if not by_action:
            raise ValueError("ACTION_CATALOG_EMPTY")
        object.__setattr__(self, "_by_action", MappingProxyType(by_action))
        object.__setattr__(self, "_by_command", MappingProxyType(by_command))

    def __setattr__(self, name: str, value: object) -> None:
        raise AttributeError("ActionCatalog is immutable")

    @property
    def action_ids(self) -> frozenset[str]:
        return frozenset(self._by_action)

    @property
    def entries(self) -> Mapping[str, CatalogEntry]:
        return self._by_action

    def entry(self, action_id: object) -> CatalogEntry | None:
        return self._by_action.get(action_id) if isinstance(action_id, str) else None

    def for_command(
        self, command_type: object, command_version: object
    ) -> CatalogEntry | None:
        """The entry for an exact Core command type and version; no coercion."""
        if not isinstance(command_type, str) or type(command_version) is not int:
            return None
        return self._by_command.get((command_type, command_version))


DEFAULT_CATALOG = ActionCatalog(
    (
        CatalogEntry("PlaceLotOnHold", 1, "PlaceLotOnHold", 1),
        CatalogEntry("ReleaseMaterialHold", 1, "ReleaseMaterialHold", 1),
        CatalogEntry("CreateMaintenanceWorkOrder", 1, "CreateMaintenanceWorkOrder", 1),
        CatalogEntry("DispatchLot", 1, "DispatchLot", 1),
    )
)
