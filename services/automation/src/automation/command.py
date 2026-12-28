"""Core operational command v1: schema check and the digest that binds an approval.

The schema is the published ``core.operational-command.v1`` contract, read through
the contract registry (hash-verified). Automation never imports Core's code.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:  # the registry is loaded only where a schema is actually checked
    from cap_contracts.boundary import BoundaryValidator

CORE_COMMAND_CONTRACT = "core.operational-command.v1"


class CommandSchema(Protocol):
    def violations(self, command: object) -> tuple[str, ...]:
        """Schema violations as JSON-pointer paths and keywords; empty means valid."""
        ...


class CoreCommandSchema:
    def __init__(self, validator: BoundaryValidator) -> None:
        self._validator = validator

    @classmethod
    def from_repo(cls, repo_root: Path) -> CoreCommandSchema:
        from cap_contracts.boundary import BoundaryValidator
        from cap_contracts.registry import Registry

        registry = Registry.load(repo_root / "packages" / "contracts" / "registry")
        declaration = registry.get(CORE_COMMAND_CONTRACT)
        return cls(BoundaryValidator(declaration, repo_root))

    def violations(self, command: object) -> tuple[str, ...]:
        from cap_contracts.boundary import ContractViolation

        try:
            self._validator.validate(command, role="producer")
        except ContractViolation as error:
            return error.violations
        return ()


def snapshot(command: object) -> object:
    """An isolated, JSON-pure copy taken once; every later check and send uses it.

    Anything that cannot be copied this way (not JSON data) becomes ``None``, which
    the schema rejects, so a caller-owned object is never read twice.
    """
    try:
        return json.loads(json.dumps(command, allow_nan=False))
    except (TypeError, ValueError):
        return None


def command_digest(command: Mapping[str, Any]) -> str:
    """Digest of the exact command content an approval binds.

    This is Automation's binding, not Core's idempotency fingerprint.
    """
    encoded = json.dumps(
        command, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return "sha256:" + hashlib.sha256(encoded).hexdigest()
