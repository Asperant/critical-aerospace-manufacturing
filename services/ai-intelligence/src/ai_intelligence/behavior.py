"""Immutable identity for provider behavior and per-run binding."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from enum import StrEnum


class ProviderMode(StrEnum):
    REMOTE = "REMOTE"
    LOCAL = "LOCAL"
    DETERMINISTIC = "DETERMINISTIC"


def _required_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be nonblank")


@dataclass(frozen=True)
class ProviderIdentity:
    """Configured provider/model identity; a mutable alias is not a weight digest."""

    provider_id: str
    model_id: str
    mode: ProviderMode
    provider_version: str
    model_revision: str | None

    def __post_init__(self) -> None:
        _required_text("provider_id", self.provider_id)
        _required_text("model_id", self.model_id)
        _required_text("provider_version", self.provider_version)
        if not isinstance(self.mode, ProviderMode):
            raise ValueError("mode must be a canonical ProviderMode")
        if self.model_revision is not None:
            _required_text("model_revision", self.model_revision)
        if self.mode is ProviderMode.DETERMINISTIC and self.model_revision is not None:
            raise ValueError("deterministic providers cannot claim a model revision")

    def as_dict(self) -> dict[str, str | None]:
        return {
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "mode": self.mode.value,
            "provider_version": self.provider_version,
            "model_revision": self.model_revision,
        }


@dataclass(frozen=True)
class AIBehaviorBundle:
    """Exact immutable version references that identify behavior for one run."""

    provider: ProviderIdentity
    prompt_version: str
    toolset_version: str
    retrieval_config_version: str | None
    agent_config_version: str
    runtime_config_version: str
    policy_guardrail_version: str

    def __post_init__(self) -> None:
        if not isinstance(self.provider, ProviderIdentity):
            raise ValueError("provider identity is required")
        for name in (
            "prompt_version",
            "toolset_version",
            "agent_config_version",
            "runtime_config_version",
            "policy_guardrail_version",
        ):
            _required_text(name, getattr(self, name))
        if self.retrieval_config_version is not None:
            _required_text("retrieval_config_version", self.retrieval_config_version)
        if self.provider.mode is ProviderMode.DETERMINISTIC:
            raise ValueError(
                "deterministic baseline identity is not an LLM behavior bundle"
            )

    def as_dict(self) -> dict[str, object]:
        return {
            "provider": self.provider.as_dict(),
            "prompt_version": self.prompt_version,
            "toolset_version": self.toolset_version,
            "retrieval_config_version": self.retrieval_config_version,
            "agent_config_version": self.agent_config_version,
            "runtime_config_version": self.runtime_config_version,
            "policy_guardrail_version": self.policy_guardrail_version,
        }

    @property
    def version(self) -> str:
        """Content-addressed version; any constituent change produces a new ID."""

        encoded = json.dumps(
            self.as_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=True
        ).encode("utf-8")
        return f"sha256:{hashlib.sha256(encoded).hexdigest()}"
