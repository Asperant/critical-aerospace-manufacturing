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
import stat
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Any

import httpx

from .behavior import ProviderIdentity, ProviderMode
from .egress import FieldEgressAttestation, OutboundPayload
from .http_provider import OpenAICompatibleHttpProvider, SecretValueSource
from .orchestrator import AgentState, ProviderRequest
from .tool_registry import AuthorizedToolSpec, ToolContext, ToolRegistry

GROQ_CHAT_COMPLETIONS_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_GPT_OSS_120B_MODEL_ID = "openai/gpt-oss-120b"
GEMINI_CHAT_COMPLETIONS_URL = (
    "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
)
GEMINI_API_MODEL_IDS = frozenset(
    {
        "gemini-3.5-flash-lite",
        "gemini-3.1-flash-lite",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.6-flash",
        "gemini-3-flash-preview",
        "gemini-helium",
        "gemini-2.5-flash-lite",
    }
)
GROQ_FREE_RPM = 10
GROQ_FREE_TPM = 8000
GROQ_FREE_WINDOW_SECONDS = 60.0
GROQ_FREE_RPD = 100
GROQ_FREE_TPD = 200_000
GROQ_FREE_DAILY_WINDOW_SECONDS = 86400.0

ToolSpecResolver = Callable[[ProviderRequest], Sequence[AuthorizedToolSpec]]
FinalPhaseChecker = Callable[[ProviderRequest], bool]

_ALLOWED_OUTCOMES = (
    "COMPLETED",
    "ROOT_CAUSE_NOT_ESTABLISHED",
    "CONFLICTING_EVIDENCE",
    "DEGRADED",
    "HUMAN_INPUT_REQUIRED",
)

_UNSUPPORTED_STRICT_KEYS = frozenset(
    {
        "$schema",
        "$id",
        "title",
        "description",
        "format",
        "allOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
        "dependentRequired",
        "dependentSchemas",
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
        "pattern",
        "minItems",
        "maxItems",
        "uniqueItems",
        "default",
        "examples",
    }
)


class TurnPhaseMode(StrEnum):
    TOOL_REQUIRED = "TOOL_REQUIRED"
    PHASE_COMPLETE_ONLY = "PHASE_COMPLETE_ONLY"
    FLEXIBLE = "FLEXIBLE"


@dataclass(frozen=True, slots=True)
class TurnContractPolicy:
    """Single source of truth driving both strict JSON Schema and system prompt."""

    phase: AgentState
    turn_mode: TurnPhaseMode
    is_final_phase: bool
    tools: tuple[AuthorizedToolSpec, ...]
    final_output_schema: Mapping[str, Any] | None = None

    @property
    def phase_complete_rule(self) -> str:
        if self.turn_mode is TurnPhaseMode.TOOL_REQUIRED:
            return "false"
        if self.turn_mode is TurnPhaseMode.PHASE_COMPLETE_ONLY:
            return "true"
        return "boolean (true when finishing phase, false if requesting tools)"

    @property
    def tool_calls_rule(self) -> str:
        if not self.tools or self.turn_mode is TurnPhaseMode.PHASE_COMPLETE_ONLY:
            return "[] (must be empty array)"
        if self.turn_mode is TurnPhaseMode.TOOL_REQUIRED:
            return "non-empty array of authorized tool calls"
        return "array of authorized tool calls (or [] when phase_complete is true)"

    @property
    def phase_output_rule(self) -> str:
        if self.turn_mode is TurnPhaseMode.TOOL_REQUIRED:
            return "null"
        if self.turn_mode is TurnPhaseMode.PHASE_COMPLETE_ONLY:
            return 'object {"status": string, "summary": string, "evidence_refs": string[]}'
        return 'object {"status", "summary", "evidence_refs"} if phase_complete=true else null'

    @property
    def final_output_rule(self) -> str:
        if not self.is_final_phase or self.turn_mode is TurnPhaseMode.TOOL_REQUIRED:
            return "null"
        if self.turn_mode is TurnPhaseMode.PHASE_COMPLETE_ONLY:
            return "non-null ai.root-cause-assessment.v2 object"
        return "ai.root-cause-assessment.v2 object if phase_complete=true else null"

    @property
    def requested_outcome_rule(self) -> str:
        if not self.is_final_phase or self.turn_mode is TurnPhaseMode.TOOL_REQUIRED:
            return "null"
        return f"one of {list(_ALLOWED_OUTCOMES)} or null"


def resolve_turn_contract_policy(
    request: ProviderRequest,
    tools: Sequence[AuthorizedToolSpec],
    *,
    is_final_phase: bool = False,
    final_output_schema: Mapping[str, Any] | None = None,
    required_tool_phases: frozenset[AgentState] = frozenset(),
    turn_mode: TurnPhaseMode | None = None,
) -> TurnContractPolicy:
    """Resolve the single TurnContractPolicy for a phase and turn state."""
    if turn_mode is not None:
        resolved_mode = turn_mode
    elif not tools:
        resolved_mode = TurnPhaseMode.PHASE_COMPLETE_ONLY
    elif request.phase in required_tool_phases and not request.phase_tool_results:
        resolved_mode = TurnPhaseMode.TOOL_REQUIRED
    elif request.phase in required_tool_phases and request.phase_tool_results:
        resolved_mode = TurnPhaseMode.PHASE_COMPLETE_ONLY
    else:
        resolved_mode = TurnPhaseMode.FLEXIBLE
    return TurnContractPolicy(
        phase=request.phase,
        turn_mode=resolved_mode,
        is_final_phase=is_final_phase,
        tools=tuple(tools),
        final_output_schema=final_output_schema,
    )


_BASE_SYSTEM_PROMPT = (
    "You are an aerospace manufacturing Root Cause Analysis (RCA) engine. "
    "Return ONLY a single JSON object matching ai.agent-provider-turn.v1 with exact keys: "
    '"schema_version" ("ai.agent-provider-turn.v1"), '
    '"phase_complete", "tool_calls", "phase_output", "final_output", "requested_outcome". '
    "Do not invent evidence or execute protected actions."
)


def _escape_pointer_part(part: str | int) -> str:
    return str(part).replace("~", "~0").replace("/", "~1")


def _json_leaf_paths(value: Any, prefix: str = "") -> list[str]:
    if isinstance(value, Mapping):
        paths: list[str] = []
        for key, item in value.items():
            paths.extend(
                _json_leaf_paths(item, f"{prefix}/{_escape_pointer_part(key)}")
            )
        return paths
    if isinstance(value, list):
        paths = []
        for index, item in enumerate(value):
            paths.extend(_json_leaf_paths(item, f"{prefix}/{index}"))
        return paths
    return [prefix or "/"]


def _strictify_schema_node(node: Any) -> Any:
    """Normalize a JSON Schema node for OpenAI/Groq strict: true mode."""
    if isinstance(node, list):
        return [_strictify_schema_node(item) for item in node]
    if not isinstance(node, Mapping):
        return node
    result: dict[str, Any] = {}
    for key, value in node.items():
        if key in _UNSUPPORTED_STRICT_KEYS:
            continue
        if key == "const":
            result["enum"] = [value]
            continue
        result[key] = _strictify_schema_node(value)
    if result.get("type") == "object" or "properties" in result:
        props = result.get("properties")
        if isinstance(props, Mapping):
            result["type"] = "object"
            result["additionalProperties"] = False
            if props:
                result["required"] = sorted(props.keys())
            else:
                result.pop("required", None)
    return result


def agent_provider_turn_response_format(
    tools: Sequence[AuthorizedToolSpec],
    *,
    is_final_phase: bool = False,
    final_output_schema: Mapping[str, Any] | None = None,
    turn_mode: TurnPhaseMode | None = None,
) -> dict[str, Any]:
    """Build strict JSON Schema response_format for ai.agent-provider-turn.v1."""
    mode = turn_mode or (
        TurnPhaseMode.PHASE_COMPLETE_ONLY if not tools else TurnPhaseMode.FLEXIBLE
    )
    if mode is TurnPhaseMode.TOOL_REQUIRED and not tools:
        raise ValueError("TOOL_REQUIRED mode requires at least one authorized tool")

    if tools:
        tool_call_item_schema: dict[str, Any] = {
            "anyOf": [
                {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["tool_id", "input"],
                    "properties": {
                        "tool_id": {"type": "string", "enum": [spec.tool_id]},
                        "input": _strictify_schema_node(
                            deepcopy(dict(spec.input_schema))
                        ),
                    },
                }
                for spec in tools
            ]
        }
        tool_calls_schema: dict[str, Any] = {
            "type": "array",
            "items": tool_call_item_schema,
        }
    else:
        tool_calls_schema = {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["tool_id", "input"],
                "properties": {
                    "tool_id": {"type": "string"},
                    "input": {
                        "type": "object",
                        "additionalProperties": False,
                    },
                },
            },
        }

    phase_output_obj: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": ["status", "summary", "evidence_refs"],
        "properties": {
            "status": {"type": "string"},
            "summary": {"type": "string"},
            "evidence_refs": {
                "type": "array",
                "items": {"type": "string"},
            },
        },
    }

    if mode is TurnPhaseMode.TOOL_REQUIRED:
        phase_complete_schema: dict[str, Any] = {"type": "boolean", "enum": [False]}
        phase_output_schema: dict[str, Any] = {"type": "null"}
    elif mode is TurnPhaseMode.PHASE_COMPLETE_ONLY:
        phase_complete_schema = {"type": "boolean", "enum": [True]}
        phase_output_schema = phase_output_obj
    else:
        phase_complete_schema = {"type": "boolean"}
        phase_output_schema = {"anyOf": [phase_output_obj, {"type": "null"}]}

    root_defs: dict[str, Any] = {}
    if not is_final_phase or mode is TurnPhaseMode.TOOL_REQUIRED:
        final_schema: dict[str, Any] = {"type": "null"}
        outcome_schema: dict[str, Any] = {"type": "null"}
    else:
        outcome_schema = {
            "anyOf": [
                {"type": "string", "enum": list(_ALLOWED_OUTCOMES)},
                {"type": "null"},
            ]
        }
        if final_output_schema is not None:
            raw_copy = deepcopy(dict(final_output_schema))
            raw_defs = raw_copy.pop("$defs", None)
            if isinstance(raw_defs, Mapping):
                root_defs = _strictify_schema_node(raw_defs)
            strict_final = _strictify_schema_node(raw_copy)
        else:
            strict_final = phase_output_obj
        if mode is TurnPhaseMode.PHASE_COMPLETE_ONLY:
            final_schema = strict_final
        else:
            final_schema = {"anyOf": [strict_final, {"type": "null"}]}

    schema: dict[str, Any] = {
        "type": "object",
        "additionalProperties": False,
        "required": [
            "schema_version",
            "phase_complete",
            "tool_calls",
            "phase_output",
            "final_output",
            "requested_outcome",
        ],
        "properties": {
            "schema_version": {
                "type": "string",
                "enum": ["ai.agent-provider-turn.v1"],
            },
            "phase_complete": phase_complete_schema,
            "tool_calls": tool_calls_schema,
            "phase_output": phase_output_schema,
            "final_output": final_schema,
            "requested_outcome": outcome_schema,
        },
    }
    if root_defs:
        schema["$defs"] = root_defs

    return {
        "type": "json_schema",
        "json_schema": {
            "name": "ai_agent_provider_turn_v1",
            "strict": True,
            "schema": schema,
        },
    }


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


def render_system_prompt(
    tools: Sequence[AuthorizedToolSpec] | TurnContractPolicy,
) -> str:
    """Render the system prompt from a TurnContractPolicy or tool list."""
    if isinstance(tools, TurnContractPolicy):
        policy = tools
        tool_list = policy.tools
        phase_rules = (
            f"Current phase: {policy.phase.value} (mode={policy.turn_mode.value}, "
            f"is_final_phase={str(policy.is_final_phase).lower()}). "
            "Required field rules for this turn: "
            f"phase_complete={policy.phase_complete_rule}; "
            f"tool_calls={policy.tool_calls_rule}; "
            f"phase_output={policy.phase_output_rule}; "
            f"final_output={policy.final_output_rule}; "
            f"requested_outcome={policy.requested_outcome_rule}."
        )
        if policy.is_final_phase and policy.final_output_schema is not None:
            phase_rules += (
                " For final_output (ai.root-cause-assessment.v2): "
                'contract_version="ai.root-cause-assessment.v2", '
                "assessment_id must be a valid UUID, created_at and observed_at must be RFC3339 date-time strings, "
                "evidence_set_sha256 must be a 64-char lowercase hex SHA-256, "
                'if status="ASSESSMENT_READY" include >=1 hypothesis (and reference only valid evidence_id values), '
                'if status="INSUFFICIENT_EVIDENCE" hypotheses MUST be [].'
            )
    else:
        tool_list = tools
        phase_rules = ""

    if not tool_list:
        tools_text = (
            'Authorized tools for this phase and world: none ("tool_calls" MUST be []).'
        )
    else:
        encoded_tools = json.dumps(
            [
                {
                    "tool_id": spec.tool_id,
                    "authority": spec.authority.value,
                    "description": spec.description,
                    "input_schema": dict(spec.input_schema),
                }
                for spec in tool_list
            ],
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        tools_text = (
            "Authorized tools for this phase and world "
            f"(use ONLY these exact tool_id values and input schemas): {encoded_tools}"
        )
    parts = [_BASE_SYSTEM_PROMPT]
    if phase_rules:
        parts.append(phase_rules)
    parts.append(tools_text)
    return " ".join(parts)


def zero_cost_usage(input_tokens: int, output_tokens: int) -> Decimal:
    """Enforce zero-monetary-cost accounting for free-tier evaluations."""
    del input_tokens, output_tokens
    return Decimal("0")


_FULL_DOCUMENT_TEXT_PHASES = frozenset(
    {AgentState.EVIDENCE_NORMALIZATION, AgentState.HYPOTHESIS_GENERATION}
)


def _compact_documentary_context_for_phase(
    doc_ctx: Mapping[str, Any], phase: AgentState
) -> dict[str, Any]:
    """Project documentary context per phase without weakening citation or egress rules."""
    if doc_ctx.get("schema") != "ai.rca-provider-context.v1":
        return dict(doc_ctx)
    if phase in _FULL_DOCUMENT_TEXT_PHASES:
        return dict(doc_ctx)
    raw_untrusted = doc_ctx.get("untrusted_document_data")
    compacted_untrusted: Any = raw_untrusted
    if isinstance(raw_untrusted, Mapping):
        raw_docs = raw_untrusted.get("documents")
        compacted_docs: list[dict[str, Any]] = []
        if isinstance(raw_docs, Sequence) and not isinstance(raw_docs, str | bytes):
            for doc in raw_docs:
                if not isinstance(doc, Mapping):
                    continue
                raw_text = doc.get("content")
                if raw_text is None:
                    raw_text = doc.get("text")
                excerpt = str(raw_text or "")[:160]
                compacted_docs.append(
                    {
                        "citation_id": doc.get("citation_id"),
                        "content_sha256": doc.get("content_sha256"),
                        "excerpt": excerpt,
                        "full_text_omitted_for_phase": True,
                    }
                )
        compacted_untrusted = {
            "schema": raw_untrusted.get("schema", "untrusted-document-data/v1"),
            "instruction_authority": raw_untrusted.get("instruction_authority", "NONE"),
            "documents": compacted_docs,
        }
    return {
        "schema": doc_ctx["schema"],
        "corpus_version_id": doc_ctx.get("corpus_version_id"),
        "retrieval_profile_id": doc_ctx.get("retrieval_profile_id"),
        "citations": doc_ctx.get("citations", []),
        "untrusted_document_data": compacted_untrusted,
    }


def _serialize_request_context(request: ProviderRequest) -> dict[str, Any]:
    input_ctx = dict(request.input_context)
    raw_doc_ctx = input_ctx.get("documentary_context")
    if isinstance(raw_doc_ctx, Mapping):
        input_ctx["documentary_context"] = _compact_documentary_context_for_phase(
            raw_doc_ctx, request.phase
        )
    return {
        "agent_run_id": request.agent_run_id,
        "task_type": request.task_type,
        "phase": request.phase.value,
        "input_context": input_ctx,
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
    is_final_phase: FinalPhaseChecker | None = None,
    final_output_schema: Mapping[str, Any] | None = None,
    required_tool_phases: frozenset[AgentState] = frozenset(),
) -> int:
    """Conservative deterministic token estimate (~4 chars/token + prompt + schema)."""
    tools = resolve_tools(request) if resolve_tools is not None else ()
    final_phase = is_final_phase(request) if is_final_phase is not None else False
    policy = resolve_turn_contract_policy(
        request,
        tools,
        is_final_phase=final_phase,
        final_output_schema=final_output_schema,
        required_tool_phases=required_tool_phases,
    )
    system_prompt = render_system_prompt(policy)
    response_format_json = json.dumps(
        agent_provider_turn_response_format(
            policy.tools,
            is_final_phase=policy.is_final_phase,
            final_output_schema=policy.final_output_schema,
            turn_mode=policy.turn_mode,
        ),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    serialized = json.dumps(
        _serialize_request_context(request),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    total_chars = len(system_prompt) + len(response_format_json) + len(serialized)
    return max(1, math.ceil(total_chars / 4))


@dataclass(frozen=True, slots=True)
class OpenAICompatibleChatPayloadBuilder:
    """Build egress-attested Chat Completions payloads for GatewayAgentProvider."""

    model_id: str
    source_ref: str
    external_processing_permitted: bool = False
    temperature: float = 0.0
    resolve_tools: ToolSpecResolver | None = None
    is_final_phase: FinalPhaseChecker | None = None
    final_output_schema: Mapping[str, Any] | None = None
    required_tool_phases: frozenset[AgentState] = frozenset()

    def __post_init__(self) -> None:
        if not self.model_id.strip():
            raise ValueError("model_id is required")
        if not self.source_ref.strip():
            raise ValueError("source_ref is required")
        if type(self.external_processing_permitted) is not bool:
            raise ValueError("external_processing_permitted must be a boolean")
        if self.resolve_tools is not None and not callable(self.resolve_tools):
            raise ValueError("resolve_tools must be callable")
        if self.is_final_phase is not None and not callable(self.is_final_phase):
            raise ValueError("is_final_phase must be callable")

    def __call__(
        self,
        request: ProviderRequest,
        max_output_tokens: int,
        remaining_cost: Decimal,
        cost_unit: str,
    ) -> OutboundPayload:
        del remaining_cost, cost_unit
        tools = self.resolve_tools(request) if self.resolve_tools is not None else ()
        final_phase = (
            self.is_final_phase(request) if self.is_final_phase is not None else False
        )
        policy = resolve_turn_contract_policy(
            request,
            tools,
            is_final_phase=final_phase,
            final_output_schema=self.final_output_schema,
            required_tool_phases=self.required_tool_phases,
        )
        system_prompt = render_system_prompt(policy)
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
            "response_format": agent_provider_turn_response_format(
                policy.tools,
                is_final_phase=policy.is_final_phase,
                final_output_schema=policy.final_output_schema,
                turn_mode=policy.turn_mode,
            ),
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
        }
        attestations = tuple(
            FieldEgressAttestation(
                path=path,
                source_ref=self.source_ref,
                project_secret=False,
                oracle_truth=False,
                external_processing_permitted=self.external_processing_permitted,
            )
            for path in _json_leaf_paths(body)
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


def gemini_identity(
    model_id: str,
    *,
    model_revision: str | None = None,
    provider_version: str = "gemini-openai-compatible-v1",
) -> ProviderIdentity:
    """Return an explicitly named Gemini API identity from the documented pool.

    This only validates the public model code. Free-tier eligibility and
    structured-turn compatibility still require project-specific verification
    before a model is enabled for runtime routing.
    """
    if model_id not in GEMINI_API_MODEL_IDS:
        raise ValueError("Gemini model is not in the documented candidate set")
    return ProviderIdentity(
        provider_id="google-gemini",
        model_id=model_id,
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


def file_secret_source(path: Path) -> SecretValueSource:
    """Read a private provider key file on demand without following symlinks.

    The file must be a regular file owned by the service uid and inaccessible
    to group/other users. Reading on demand supports deliberate key rotation.
    Errors contain no path or secret material.
    """
    resolved_path = Path(path)

    def _read() -> str:
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)
        try:
            descriptor = os.open(resolved_path, flags)
        except OSError as error:
            raise ValueError("provider credential file is unavailable") from error
        try:
            info = os.fstat(descriptor)
            uid_ok = info.st_uid == os.geteuid() and (info.st_mode & 0o077) == 0
            gid_ro_ok = info.st_gid == os.getegid() and (info.st_mode & 0o037) == 0
            if (
                not stat.S_ISREG(info.st_mode)
                or not (uid_ok or gid_ro_ok)
                or info.st_size > 16_384
            ):
                raise ValueError("provider credential file permissions are invalid")
            chunks: list[bytes] = []
            remaining = 16_385
            while remaining:
                chunk = os.read(descriptor, min(remaining, 4096))
                if not chunk:
                    break
                chunks.append(chunk)
                remaining -= len(chunk)
            if remaining == 0:
                raise ValueError("provider credential file is too large")
        finally:
            os.close(descriptor)
        try:
            secret = b"".join(chunks).decode("utf-8").strip()
        except UnicodeDecodeError as error:
            raise ValueError("provider credential file is invalid") from error
        if not secret:
            raise ValueError("provider credential file is empty")
        return secret

    return _read


def compose_groq_free_provider(
    *,
    secret_source: SecretValueSource | None = None,
    model_revision: str | None = None,
    endpoint: str = GROQ_CHAT_COMPLETIONS_URL,
    http_client: httpx.AsyncClient | None = None,
    require_system_fingerprint: bool = True,
    separate_runtime_fingerprint: bool | None = None,
) -> OpenAICompatibleHttpProvider:
    """Compose the zero-cost Groq OpenAI-compatible transport (no paid fallback)."""
    resolved_secret = (
        env_secret_source("GROQ_API_KEY") if secret_source is None else secret_source
    )
    separate = (
        model_revision is None
        if separate_runtime_fingerprint is None
        else separate_runtime_fingerprint
    )
    return OpenAICompatibleHttpProvider(
        identity=groq_gpt_oss_120b_identity(model_revision=model_revision),
        endpoint=endpoint,
        usage_cost=zero_cost_usage,
        secret_source=resolved_secret,
        require_system_fingerprint=require_system_fingerprint,
        separate_runtime_fingerprint=separate,
        _client=http_client,
    )


def compose_gemini_candidate_provider(
    *,
    model_id: str,
    secret_source: SecretValueSource | None = None,
    model_revision: str | None = None,
    endpoint: str = GEMINI_CHAT_COMPLETIONS_URL,
    http_client: httpx.AsyncClient | None = None,
) -> OpenAICompatibleHttpProvider:
    """Compose a zero-cost Gemini candidate transport without enabling routing.

    Google model availability and Free-tier limits depend on the API project.
    This constructor intentionally supplies no model-selection or quota policy;
    runtime activation requires those explicit bindings elsewhere.
    """
    resolved_secret = (
        env_secret_source("GEMINI_API_KEY") if secret_source is None else secret_source
    )
    return OpenAICompatibleHttpProvider(
        identity=gemini_identity(model_id, model_revision=model_revision),
        endpoint=endpoint,
        usage_cost=zero_cost_usage,
        secret_source=resolved_secret,
        require_system_fingerprint=False,
        separate_runtime_fingerprint=True,
        _client=http_client,
    )


@dataclass(frozen=True, slots=True)
class QuotaReservation:
    """Opaque token representing an atomic pre-request quota reservation."""

    reservation_id: int


@dataclass(slots=True)
class SlidingWindowQuotaGuard:
    """Thread-safe 60s (RPM/TPM) and 24h (RPD/TPD) quota guard with reservation."""

    max_rpm: int = GROQ_FREE_RPM
    max_tpm: int = GROQ_FREE_TPM
    window_seconds: float = GROQ_FREE_WINDOW_SECONDS
    max_rpd: int = GROQ_FREE_RPD
    max_tpd: int = GROQ_FREE_TPD
    daily_window_seconds: float = GROQ_FREE_DAILY_WINDOW_SECONDS
    max_short_wait_seconds: float = 0.0
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    state_path: Path | None = None
    _events: dict[int, tuple[float, int]] = field(default_factory=dict, init=False)
    _next_id: int = field(default=0, init=False)
    _blocked_until: float = field(default=0.0, init=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        if (
            self.max_rpm <= 0
            or self.max_tpm <= 0
            or self.window_seconds <= 0
            or self.max_rpd <= 0
            or self.max_tpd <= 0
            or self.daily_window_seconds < self.window_seconds
        ):
            raise ValueError("quota limits and windows must be valid positive values")
        if self.state_path is not None:
            self._load_state_unlocked(self.clock())

    def _load_state_unlocked(self, now: float) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            raw = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("PROVIDER_QUOTA_STATE_INVALID") from exc
        if (
            not isinstance(raw, Mapping)
            or raw.get("version") != 1
            or not isinstance(raw.get("events"), list)
        ):
            raise ValueError("PROVIDER_QUOTA_STATE_INVALID")
        daily_cutoff = now - self.daily_window_seconds
        for item in raw["events"]:
            if (
                not isinstance(item, list)
                or len(item) != 2
                or not isinstance(item[0], int | float)
                or isinstance(item[0], bool)
                or not math.isfinite(float(item[0]))
                or not isinstance(item[1], int)
                or isinstance(item[1], bool)
                or item[1] < 0
                or float(item[0]) > now + 5.0
            ):
                raise ValueError("PROVIDER_QUOTA_STATE_INVALID")
            if float(item[0]) > daily_cutoff:
                self._next_id += 1
                self._events[self._next_id] = (float(item[0]), item[1])
        blocked = raw.get("blocked_until")
        if (
            not isinstance(blocked, int | float)
            or isinstance(blocked, bool)
            or not math.isfinite(float(blocked))
        ):
            raise ValueError("PROVIDER_QUOTA_STATE_INVALID")
        if float(blocked) > now:
            self._blocked_until = min(float(blocked), now + self.daily_window_seconds)

    def _persist_unlocked(self, now: float) -> None:
        if self.state_path is None:
            return
        self._prune_unlocked(now)
        payload = {
            "version": 1,
            "events": [
                [ts, tokens]
                for ts, tokens in sorted(
                    self._events.values(), key=lambda item: item[0]
                )
            ],
            "blocked_until": self._blocked_until if self._blocked_until > now else 0.0,
        }
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.state_path.with_suffix(
            f"{self.state_path.suffix}.tmp.{os.getpid()}"
        )
        tmp_path.write_text(
            json.dumps(payload, separators=(",", ":")), encoding="utf-8"
        )
        os.replace(tmp_path, self.state_path)

    def _prune_unlocked(self, now: float) -> None:
        daily_cutoff = now - self.daily_window_seconds
        expired = [key for key, (ts, _) in self._events.items() if ts <= daily_cutoff]
        for key in expired:
            del self._events[key]

    def _window_events_unlocked(
        self, now: float, window: float
    ) -> list[tuple[float, int]]:
        cutoff = now - window
        return sorted(
            ((ts, tokens) for ts, tokens in self._events.values() if ts > cutoff),
            key=lambda item: item[0],
        )

    def active_usage(self, now: float | None = None) -> tuple[int, int]:
        """Return (requests_in_window, tokens_in_window) for the 60s window."""
        ts = self.clock() if now is None else now
        with self._lock:
            self._prune_unlocked(ts)
            events = self._window_events_unlocked(ts, self.window_seconds)
            return len(events), sum(tokens for _, tokens in events)

    def daily_usage(self, now: float | None = None) -> tuple[int, int]:
        """Return (requests_in_daily_window, tokens_in_daily_window) for 24h."""
        ts = self.clock() if now is None else now
        with self._lock:
            self._prune_unlocked(ts)
            events = self._window_events_unlocked(ts, self.daily_window_seconds)
            return len(events), sum(tokens for _, tokens in events)

    def _wait_for_window(
        self,
        events: list[tuple[float, int]],
        now: float,
        estimated_tokens: int,
        max_requests: int,
        max_tokens: int,
        window: float,
    ) -> float:
        if estimated_tokens > max_tokens:
            raise ValueError("single request exceeds sliding-window max_tpm")
        wait_until = now
        remaining = list(events)
        while len(remaining) >= max_requests:
            oldest_ts, _ = remaining.pop(0)
            wait_until = max(wait_until, oldest_ts + window)
        while sum(tokens for _, tokens in remaining) + estimated_tokens > max_tokens:
            oldest_ts, _ = remaining.pop(0)
            wait_until = max(wait_until, oldest_ts + window)
        return max(0.0, wait_until - now)

    def required_wait_seconds(self, now: float, estimated_tokens: int) -> float:
        """Return seconds to wait before a call fits inside both 60s and 24h windows."""
        if estimated_tokens < 0:
            raise ValueError("estimated_tokens must be non-negative")
        with self._lock:
            self._prune_unlocked(now)
            short_wait = self._wait_for_window(
                self._window_events_unlocked(now, self.window_seconds),
                now,
                estimated_tokens,
                self.max_rpm,
                self.max_tpm,
                self.window_seconds,
            )
            daily_wait = self._wait_for_window(
                self._window_events_unlocked(now, self.daily_window_seconds),
                now,
                estimated_tokens,
                self.max_rpd,
                self.max_tpd,
                self.daily_window_seconds,
            )
            blocked_wait = max(0.0, self._blocked_until - now)
            return max(short_wait, daily_wait, blocked_wait)

    def check_available(self, now: float, estimated_tokens: int) -> None:
        """Fail closed if a request at ``now`` would exceed RPM/TPM or RPD/TPD."""
        if self.required_wait_seconds(now, estimated_tokens) > 0.0:
            raise RuntimeError("PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED")

    def reserve(
        self, estimated_tokens: int, *, now: float | None = None
    ) -> QuotaReservation:
        """Atomically reserve request slot and estimated tokens before API call."""
        if estimated_tokens < 0:
            raise ValueError("estimated_tokens must be non-negative")
        while True:
            ts = self.clock() if now is None else now
            with self._lock:
                self._prune_unlocked(ts)
                short_wait = self._wait_for_window(
                    self._window_events_unlocked(ts, self.window_seconds),
                    ts,
                    estimated_tokens,
                    self.max_rpm,
                    self.max_tpm,
                    self.window_seconds,
                )
                daily_wait = self._wait_for_window(
                    self._window_events_unlocked(ts, self.daily_window_seconds),
                    ts,
                    estimated_tokens,
                    self.max_rpd,
                    self.max_tpd,
                    self.daily_window_seconds,
                )
                if daily_wait > 0.0:
                    raise RuntimeError("PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED")
                blocked_wait = max(0.0, self._blocked_until - ts)
                effective_short_wait = max(short_wait, blocked_wait)
                if effective_short_wait <= 0.0:
                    self._next_id += 1
                    res_id = self._next_id
                    self._events[res_id] = (ts, estimated_tokens)
                    self._persist_unlocked(ts)
                    return QuotaReservation(res_id)
                if (
                    now is not None
                    or estimated_tokens > self.max_tpm
                    or effective_short_wait > self.max_short_wait_seconds
                ):
                    raise RuntimeError("PROVIDER_SLIDING_WINDOW_QUOTA_EXCEEDED")
            self.sleep(effective_short_wait + 1.0)

    def reconcile(self, reservation: object, actual_tokens: int) -> None:
        """Replace pre-request token reservation with actual response usage."""
        if actual_tokens < 0:
            raise ValueError("actual_tokens must be non-negative")
        if not isinstance(reservation, QuotaReservation):
            return
        with self._lock:
            entry = self._events.get(reservation.reservation_id)
            if entry is not None:
                now = max(entry[0], self.clock())
                self._events[reservation.reservation_id] = (now, actual_tokens)
                self._persist_unlocked(now)

    def release(self, reservation: object) -> None:
        """Release unused reserved tokens on failed/timed-out request (keeps slot)."""
        if not isinstance(reservation, QuotaReservation):
            return
        with self._lock:
            entry = self._events.get(reservation.reservation_id)
            if entry is not None:
                self._events[reservation.reservation_id] = (entry[0], 0)
                self._persist_unlocked(max(entry[0], self.clock()))

    def record_rate_limit(
        self, retry_after_seconds: float | None = None, *, now: float | None = None
    ) -> None:
        """Record an upstream 429 rate-limit backoff window."""
        ts = self.clock() if now is None else now
        backoff = (
            self.window_seconds if retry_after_seconds is None else retry_after_seconds
        )
        bounded = min(max(float(backoff), 1.0), self.daily_window_seconds)
        with self._lock:
            self._blocked_until = max(self._blocked_until, ts + bounded)
            self._persist_unlocked(ts)

    def record_usage(self, now: float, total_tokens: int) -> None:
        """Record actual request + token consumption in the sliding window."""
        if total_tokens < 0:
            raise ValueError("total_tokens must be non-negative")
        with self._lock:
            self._prune_unlocked(now)
            self._next_id += 1
            self._events[self._next_id] = (now, total_tokens)
            self._persist_unlocked(now)


__all__ = [
    "FinalPhaseChecker",
    "GEMINI_API_MODEL_IDS",
    "GEMINI_CHAT_COMPLETIONS_URL",
    "GROQ_CHAT_COMPLETIONS_URL",
    "GROQ_FREE_DAILY_WINDOW_SECONDS",
    "GROQ_FREE_RPD",
    "GROQ_FREE_RPM",
    "GROQ_FREE_TPD",
    "GROQ_FREE_TPM",
    "GROQ_FREE_WINDOW_SECONDS",
    "GROQ_GPT_OSS_120B_MODEL_ID",
    "OpenAICompatibleChatPayloadBuilder",
    "QuotaReservation",
    "SlidingWindowQuotaGuard",
    "ToolSpecResolver",
    "TurnContractPolicy",
    "TurnPhaseMode",
    "agent_provider_turn_response_format",
    "authorized_tools_for_phase",
    "compose_groq_free_provider",
    "compose_gemini_candidate_provider",
    "env_secret_source",
    "file_secret_source",
    "estimate_chat_tokens",
    "groq_gpt_oss_120b_identity",
    "gemini_identity",
    "render_system_prompt",
    "resolve_turn_contract_policy",
    "zero_cost_usage",
]
