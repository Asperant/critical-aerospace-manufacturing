"""OpenAI-compatible Chat Completions payload builder and Groq free-tier helper.

Formats :class:`ProviderRequest` turns for ``GatewayAgentProvider`` using
``response_format={"type": "json_object"}`` and the ``ai.agent-provider-turn.v1``
contract. Because tool calls are represented inside that JSON turn object, the
provider never relies on simultaneous native ``tools`` and ``response_format``.
"""

from __future__ import annotations

import json
import math
import os
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import httpx

from .behavior import ProviderIdentity, ProviderMode
from .egress import FieldEgressAttestation, OutboundPayload
from .http_provider import OpenAICompatibleHttpProvider, SecretValueSource
from .orchestrator import AgentState, ProviderRequest
from .tool_registry import AuthorizedToolSpec, ToolContext, ToolRegistry

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_GPT_OSS_120B_MODEL_ID = "openai/gpt-oss-120b"

ToolSpecResolver = Callable[[ProviderRequest], Sequence[AuthorizedToolSpec]]

_BASE_SYSTEM_PROMPT = (
    "You are an aerospace manufacturing Root Cause Analysis (RCA) engine. "
    "Return ONLY a single JSON object matching ai.agent-provider-turn.v1 with exact keys: "
    '"schema_version" ("ai.agent-provider-turn.v1"), '
    '"phase_complete" (boolean), '
    '"tool_calls" (array of {"tool_id": string, "input": object}), '
    '"phase_output" (object or null), '
    '"final_output" (object or null, only when phase_complete=true in final phase), '
    '"requested_outcome" (string or null). '
    "Do not invent evidence or execute protected actions."
)


def authorized_tools_for_phase(
    registry: ToolRegistry,
    context: ToolContext,
    phase: AgentState,
    *,
    phase_allowed_tools: Mapping[AgentState, frozenset[str]] | None = None,
) -> tuple[AuthorizedToolSpec, ...]:
    """Intersect ToolRegistry authorization with optional per-phase restrictions."""
    authorized = registry.authorized_tools(context)
    if phase_allowed_tools is None:
        return authorized
    phase_allowlist = phase_allowed_tools.get(phase, frozenset())
    return tuple(spec for spec in authorized if spec.tool_id in phase_allowlist)


def render_system_prompt(tools: Sequence[AuthorizedToolSpec]) -> str:
    """Render the system prompt with only the currently authorized tools."""
    if not tools:
        return (
            f"{_BASE_SYSTEM_PROMPT} "
            'Authorized tools for this phase and world: none ("tool_calls" MUST be []).'
        )
    encoded_tools = json.dumps(
        [
            {
                "tool_id": spec.tool_id,
                "authority": spec.authority.value,
                "description": spec.description,
                "input_schema": dict(spec.input_schema),
            }
            for spec in tools
        ],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return (
        f"{_BASE_SYSTEM_PROMPT} "
        f"Authorized tools for this phase and world (use ONLY these exact tool_id values and input schemas): {encoded_tools}"
    )


def zero_cost_usage(input_tokens: int, output_tokens: int) -> Decimal:
    """Enforce zero-monetary-cost accounting for free-tier evaluations."""
    del input_tokens, output_tokens
    return Decimal("0")


def _serialize_request_context(request: ProviderRequest) -> dict[str, Any]:
    return {
        "agent_run_id": request.agent_run_id,
        "task_type": request.task_type,
        "phase": request.phase.value,
        "input_context": dict(request.input_context),
        "prior_phase_artifacts": [
            {"phase": item.phase.value, "value": dict(item.value)}
            for item in request.prior_phase_artifacts
        ],
        "phase_tool_results": [
            {
                "tool_id": item.tool_id,
                "status": item.status.value,
                "payload": dict(item.payload) if item.payload is not None else None,
            }
            for item in request.phase_tool_results
        ],
    }


def estimate_chat_tokens(
    request: ProviderRequest,
    *,
    resolve_tools: ToolSpecResolver | None = None,
) -> int:
    """Conservative deterministic token estimate (~4 chars/token + system prompt)."""
    tools = resolve_tools(request) if resolve_tools is not None else ()
    system_prompt = render_system_prompt(tools)
    serialized = json.dumps(
        _serialize_request_context(request),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return max(1, math.ceil((len(system_prompt) + len(serialized)) / 4))


@dataclass(frozen=True, slots=True)
class OpenAICompatibleChatPayloadBuilder:
    """Build egress-attested Chat Completions payloads for GatewayAgentProvider."""

    model_id: str
    source_ref: str
    external_processing_permitted: bool = False
    temperature: float = 0.0
    resolve_tools: ToolSpecResolver | None = None

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise ValueError("model_id is required")
        if not self.source_ref.strip():
            raise ValueError("source_ref is required")
        if type(self.external_processing_permitted) is not bool:
            raise ValueError("external_processing_permitted must be a boolean")
        if self.resolve_tools is not None and not callable(self.resolve_tools):
            raise ValueError("resolve_tools must be callable")

    def __call__(
        self,
        request: ProviderRequest,
        max_output_tokens: int,
        remaining_cost: Decimal,
        cost_unit: str,
    ) -> OutboundPayload:
        del remaining_cost, cost_unit
        tools = self.resolve_tools(request) if self.resolve_tools is not None else ()
        system_prompt = render_system_prompt(tools)
        user_content = json.dumps(
            _serialize_request_context(request),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        body: dict[str, Any] = {
            "model": self.model_id,
            "temperature": self.temperature,
            "max_tokens": max_output_tokens,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        leaf_paths = (
            "/model",
            "/temperature",
            "/max_tokens",
            "/response_format/type",
            "/messages/0/role",
            "/messages/0/content",
            "/messages/1/role",
            "/messages/1/content",
        )
        attestations = tuple(
            FieldEgressAttestation(
                path=path,
                source_ref=self.source_ref,
                project_secret=False,
                oracle_truth=False,
                external_processing_permitted=self.external_processing_permitted,
            )
            for path in leaf_paths
        )
        return OutboundPayload.from_mapping(body, attestations)


def groq_gpt_oss_120b_identity(
    *,
    model_revision: str | None = None,
    provider_version: str = "groq-openai-chat-v1",
) -> ProviderIdentity:
    """Return the exact ProviderIdentity for Groq's free-tier candidate."""
    return ProviderIdentity(
        provider_id="groq",
        model_id=GROQ_GPT_OSS_120B_MODEL_ID,
        mode=ProviderMode.REMOTE,
        provider_version=provider_version,
        model_revision=model_revision,
    )


def env_secret_source(
    var_name: str = "GROQ_API_KEY",
    environ: Mapping[str, str] | None = None,
) -> SecretValueSource:
    """Read a provider API key from an external environment variable on demand."""
    if not var_name.strip():
        raise ValueError("environment variable name is required")

    def _read() -> str | None:
        source = os.environ if environ is None else environ
        value = source.get(var_name, "").strip()
        if not value:
            raise ValueError(f"{var_name} is not set")
        return value

    return _read


def compose_groq_free_provider(
    *,
    secret_source: SecretValueSource | None = None,
    model_revision: str | None = None,
    endpoint: str = GROQ_CHAT_COMPLETIONS_URL,
    http_client: httpx.AsyncClient | None = None,
) -> OpenAICompatibleHttpProvider:
    """Compose the zero-cost Groq OpenAI-compatible transport (no paid fallback)."""
    resolved_secret = (
        env_secret_source("GROQ_API_KEY") if secret_source is None else secret_source
    )
    return OpenAICompatibleHttpProvider(
        identity=groq_gpt_oss_120b_identity(model_revision=model_revision),
        endpoint=endpoint,
        usage_cost=zero_cost_usage,
        secret_source=resolved_secret,
        _client=http_client,
    )


__all__ = [
    "GROQ_CHAT_COMPLETIONS_URL",
    "GROQ_GPT_OSS_120B_MODEL_ID",
    "OpenAICompatibleChatPayloadBuilder",
    "ToolSpecResolver",
    "authorized_tools_for_phase",
    "compose_groq_free_provider",
    "env_secret_source",
    "estimate_chat_tokens",
    "groq_gpt_oss_120b_identity",
    "render_system_prompt",
    "zero_cost_usage",
]
