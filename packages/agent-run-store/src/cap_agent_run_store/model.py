"""AI AgentRun persistence records and stable persistence failures."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


class AgentRunStoreError(Exception):
    """Stable failure from durable AgentRun storage."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class AgentRunRecord:
    agent_run_id: str
    state: str
    state_history: tuple[str, ...]
    policy_version: str
    toolset_version: str
    request_digest: str
    output: Mapping[str, Any] | None
    failure_code: str | None
    idempotent_replay: bool = False
