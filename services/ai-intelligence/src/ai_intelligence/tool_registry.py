"""Versioned, allowlisted tool dispatch for the AI Intelligence boundary.

The model-facing request schema remains the published ``ai.tool-interface.v1``
contract. This module adds an explicit runtime catalog, verifies each invocation
against that contract, and validates results against their owning contract/schema.
No handler can be discovered dynamically; a caller must supply the exact
allowlisted handler and a policy authorizer.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol
from uuid import UUID

from cap_contracts.boundary import BoundaryValidator, ContractViolation
from cap_contracts.registry import FileRef, Registry, load_schema
from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError

from .proposals import ProposalContext


class ToolAuthority(StrEnum):
    READ = "READ"
    SIMULATE = "SIMULATE"
    PROPOSE = "PROPOSE"


class ToolSideEffect(StrEnum):
    READ_ONLY = "READ_ONLY"
    COUNTERFACTUAL_ONLY = "COUNTERFACTUAL_ONLY"
    INTELLIGENCE_WRITE = "INTELLIGENCE_WRITE"


class WorldKind(StrEnum):
    # This enum is the exact top-level Simulator world-kind consumer surface.
    PRIMARY = "PRIMARY"
    WHAT_IF = "WHAT_IF"
    REPLAY = "REPLAY"
    EVALUATION = "EVALUATION"


class ToolResultStatus(StrEnum):
    SUCCESS = "SUCCESS"
    PARTIAL = "PARTIAL"
    NO_DATA = "NO_DATA"
    STALE = "STALE"
    UNAUTHORIZED = "UNAUTHORIZED"
    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    TIMEOUT = "TIMEOUT"
    DEPENDENCY_UNAVAILABLE = "DEPENDENCY_UNAVAILABLE"
    RATE_LIMITED = "RATE_LIMITED"
    FAILED = "FAILED"


_ERROR_STATUSES = frozenset(
    {
        ToolResultStatus.UNAUTHORIZED,
        ToolResultStatus.INVALID_ARGUMENT,
        ToolResultStatus.TIMEOUT,
        ToolResultStatus.DEPENDENCY_UNAVAILABLE,
        ToolResultStatus.RATE_LIMITED,
        ToolResultStatus.FAILED,
    }
)
_PAYLOAD_REQUIRED = frozenset({ToolResultStatus.SUCCESS, ToolResultStatus.PARTIAL})
_ERROR_CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{1,63}\Z")
_AUTHORITY_BY_ID = {
    "core.order.read": ToolAuthority.READ,
    "twin.scheduling_snapshot.read": ToolAuthority.READ,
    "sim.recovery.counterfactual": ToolAuthority.SIMULATE,
    "ai.recovery.propose": ToolAuthority.PROPOSE,
}


class ToolDispatchError(Exception):
    """Safe, payload-free rejection at the tool dispatch boundary."""

    def __init__(self, status: ToolResultStatus, code: str) -> None:
        self.status = status
        self.code = code
        super().__init__(code)


class ToolFailure(Exception):
    """A handler failure with a stable status and non-sensitive code."""

    def __init__(self, status: ToolResultStatus, code: str) -> None:
        if status not in _ERROR_STATUSES and status not in {
            ToolResultStatus.NO_DATA,
            ToolResultStatus.STALE,
        }:
            raise ValueError("ToolFailure requires a failure or unavailable status")
        self.status = status
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class ActorContext:
    """Trusted initiating-actor context; never selected by provider output."""

    initiated_by: str
    service_identity: str
    delegated_actor: str | None
    correlation_id: str
    agent_run_id: str

    def __post_init__(self) -> None:
        if not self.initiated_by.strip() or not self.service_identity.strip():
            raise ValueError("initiating actor and service identity are required")
        if self.delegated_actor is not None and not self.delegated_actor.strip():
            raise ValueError("delegated_actor must be nonblank when provided")
        if not self.correlation_id.strip():
            raise ValueError("correlation_id must be nonblank")
        try:
            UUID(self.agent_run_id)
        except (ValueError, TypeError, AttributeError):
            raise ValueError("agent_run_id must be a UUID") from None


@dataclass(frozen=True)
class ToolContext:
    """Trusted, run-scoped context assembled outside model-controlled input."""

    world_id: str
    world_kind: WorldKind
    task_type: str
    allowed_tool_ids: frozenset[str]
    actor_context: ActorContext | None = None
    proposal_context: ProposalContext | None = None

    def __post_init__(self) -> None:
        if not self.world_id.strip() or not self.task_type.strip():
            raise ValueError("world_id and task_type must be nonblank")
        if not isinstance(self.world_kind, WorldKind):
            raise ValueError("world_kind must be a canonical WorldKind")
        if self.actor_context is not None and not isinstance(
            self.actor_context, ActorContext
        ):
            raise ValueError("actor_context must be a trusted ActorContext")
        if self.proposal_context is not None and not isinstance(
            self.proposal_context, ProposalContext
        ):
            raise ValueError("proposal_context must be trusted ProposalContext")
        if (
            self.proposal_context is not None
            and self.proposal_context.world_id != self.world_id
        ):
            raise ValueError("proposal context world must match tool context world")


@dataclass(frozen=True)
class ToolInvocation:
    tool_id: str
    tool_version: int
    invocation_id: str
    world_id: str
    authority: ToolAuthority
    input: Mapping[str, Any]


@dataclass(frozen=True)
class ToolHandlerResult:
    status: ToolResultStatus
    payload: Mapping[str, Any] | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class ToolResult:
    tool_id: str
    tool_version: int
    invocation_id: str
    world_id: str
    status: ToolResultStatus
    payload: Mapping[str, Any] | None = None
    error_code: str | None = None

    def as_dict(self) -> dict[str, Any]:
        value: dict[str, Any] = {
            "tool_id": self.tool_id,
            "tool_version": self.tool_version,
            "invocation_id": self.invocation_id,
            "world_id": self.world_id,
            "status": self.status.value,
        }
        if self.payload is not None:
            value["payload"] = dict(self.payload)
        if self.error_code is not None:
            value["error_code"] = self.error_code
        return value


@dataclass(frozen=True)
class ToolDefinition:
    tool_id: str
    name: str
    version: int
    description: str
    authority: ToolAuthority
    side_effect: ToolSideEffect
    input_schema_name: str
    output_schema_kind: str
    output_schema_ref: str
    allowed_world_kinds: frozenset[WorldKind]
    timeout_seconds: float
    max_retries: int
    freshness_semantics: str
    data_classification: str


class ToolHandler(Protocol):
    def __call__(
        self, invocation: ToolInvocation, context: ToolContext
    ) -> Awaitable[ToolHandlerResult]: ...


Authorizer = Callable[[ToolDefinition, ToolContext], bool]


@dataclass(frozen=True)
class AuthorizedToolSpec:
    """Read-only tool metadata and input schema authorized for a ToolContext."""

    tool_id: str
    description: str
    authority: ToolAuthority
    input_schema: Mapping[str, Any]


@dataclass(frozen=True)
class _LoadedDefinition:
    definition: ToolDefinition
    input_validator: Draft202012Validator
    output_validator: Draft202012Validator | BoundaryValidator


class ToolRegistry:
    """Immutable catalog and bounded dispatcher for the four published tools."""

    def __init__(
        self,
        definitions: Mapping[str, _LoadedDefinition],
        result_validator: Draft202012Validator,
        handlers: Mapping[str, ToolHandler],
        authorizer: Authorizer,
    ) -> None:
        if not callable(authorizer):
            raise ValueError("an authorizer is required")
        if set(handlers) - set(definitions):
            raise ValueError("handler set contains an unregistered tool")
        self._definitions = dict(definitions)
        self._result_validator = result_validator
        self._handlers = dict(handlers)
        self._authorizer = authorizer

    @classmethod
    def load(
        cls,
        repo_root: Path,
        *,
        handlers: Mapping[str, ToolHandler] | None = None,
        authorizer: Authorizer,
    ) -> ToolRegistry:
        root = repo_root.resolve()
        contract_registry = Registry.load(root / "packages/contracts/registry")
        invocation_declaration = contract_registry.get("ai.tool-interface.v1")
        invocation_schema = load_schema(invocation_declaration.output_schema, root)
        allowlist = cls._parse_allowlist(
            invocation_declaration.semantics.get("allowlist")
        )

        catalog_path = (
            root / "services/ai-intelligence/contracts/v1/tool-catalog.v1.json"
        )
        catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
        if catalog.get("schema_version") != "cap-ai-tool-catalog-v1":
            raise ValueError("unsupported tool catalog version")
        result_schema_ref = FileRef.from_value(
            catalog.get("result_schema"), "result_schema"
        )
        result_schema = load_schema(result_schema_ref, root)
        result_validator = Draft202012Validator(
            result_schema, format_checker=Draft202012Validator.FORMAT_CHECKER
        )

        entries = catalog.get("tools")
        if not isinstance(entries, list):
            raise ValueError("tool catalog must contain a tools array")
        definitions: dict[str, _LoadedDefinition] = {}
        for raw in entries:
            definition, input_validator, output_validator = cls._load_definition(
                raw, invocation_schema, contract_registry, root
            )
            if definition.tool_id in definitions:
                raise ValueError("duplicate tool id in catalog")
            definitions[definition.tool_id] = _LoadedDefinition(
                definition, input_validator, output_validator
            )
        if set(definitions) != set(allowlist):
            raise ValueError("runtime catalog and contract allowlist differ")
        if {
            tool_id: item.definition.authority for tool_id, item in definitions.items()
        } != allowlist:
            raise ValueError("runtime authority tags and contract allowlist differ")
        if set(handlers or {}) - set(definitions):
            raise ValueError("handler set contains an unregistered tool")
        return cls(definitions, result_validator, handlers or {}, authorizer)

    @staticmethod
    def _parse_allowlist(raw: object) -> dict[str, ToolAuthority]:
        if not isinstance(raw, str):
            raise ValueError("contract allowlist is missing")
        result: dict[str, ToolAuthority] = {}
        for entry in raw.split(","):
            try:
                tool_id, authority = entry.strip().split(":", maxsplit=1)
                result[tool_id] = ToolAuthority(authority)
            except (ValueError, TypeError):
                raise ValueError("contract allowlist is malformed") from None
        if len(result) != len(raw.split(",")) or set(result) != set(_AUTHORITY_BY_ID):
            raise ValueError("contract allowlist contains an unexpected tool surface")
        if result != _AUTHORITY_BY_ID:
            raise ValueError("contract allowlist authority mapping changed")
        return result

    @staticmethod
    def _load_definition(
        raw: object,
        invocation_schema: dict[str, Any],
        contract_registry: Registry,
        root: Path,
    ) -> tuple[
        ToolDefinition,
        Draft202012Validator,
        Draft202012Validator | BoundaryValidator,
    ]:
        if not isinstance(raw, dict):
            raise ValueError("tool definition is malformed")
        try:
            tool_id = str(raw["tool_id"])
            authority = ToolAuthority(raw["authority"])
            schema_name = str(raw["input_schema_name"])
            schema = invocation_schema["$defs"][schema_name]
            version = int(raw["version"])
            side_effect = ToolSideEffect(raw["side_effect"])
            output_kind = str(raw["output_schema_kind"])
            output_ref = str(raw["output_schema_ref"])
            world_kinds = frozenset(
                WorldKind(item) for item in raw["allowed_world_kinds"]
            )
            timeout_seconds = float(raw["timeout_seconds"])
            max_retries = int(raw["max_retries"])
            freshness = str(raw["freshness_semantics"])
            classification = str(raw["data_classification"])
            name = str(raw["name"])
            description = str(raw["description"])
        except (KeyError, TypeError, ValueError):
            raise ValueError("tool definition fields are invalid") from None
        if schema["properties"]["tool_id"].get("const") != tool_id:
            raise ValueError("input schema tool identity mismatch")
        if schema["properties"]["tool_version"].get("const") != version:
            raise ValueError("input schema tool version mismatch")
        if schema["properties"]["authority"].get("const") != authority.value:
            raise ValueError("input schema authority mismatch")
        if _AUTHORITY_BY_ID.get(tool_id) is not authority:
            raise ValueError("tool id is not in the fixed allowlist")
        if not world_kinds or timeout_seconds <= 0 or max_retries != 0:
            raise ValueError("tool runtime policy must be bounded and explicit")

        if output_kind == "contract":
            output_validator: Draft202012Validator | BoundaryValidator = (
                BoundaryValidator(contract_registry.get(output_ref), root)
            )
        elif output_kind == "json-schema":
            schema_ref = FileRef.from_value(raw["output_schema"], "output_schema")
            path = (root / schema_ref.path).resolve()
            if not path.is_relative_to(root / "services/ai-intelligence/contracts/v1"):
                raise ValueError("tool output schema escapes the AI contract directory")
            output_schema = load_schema(schema_ref, root)
            output_validator = Draft202012Validator(
                output_schema,
                format_checker=Draft202012Validator.FORMAT_CHECKER,
            )
        else:
            raise ValueError("unknown tool output schema kind")

        definition = ToolDefinition(
            tool_id=tool_id,
            name=name,
            version=version,
            description=description,
            authority=authority,
            side_effect=side_effect,
            input_schema_name=schema_name,
            output_schema_kind=output_kind,
            output_schema_ref=output_ref,
            allowed_world_kinds=world_kinds,
            timeout_seconds=timeout_seconds,
            max_retries=max_retries,
            freshness_semantics=freshness,
            data_classification=classification,
        )
        return (
            definition,
            Draft202012Validator(
                schema, format_checker=Draft202012Validator.FORMAT_CHECKER
            ),
            output_validator,
        )

    @property
    def definitions(self) -> Mapping[str, ToolDefinition]:
        return {
            tool_id: loaded.definition for tool_id, loaded in self._definitions.items()
        }

    def authorized_tools(self, context: ToolContext) -> tuple[AuthorizedToolSpec, ...]:
        """Return only tools permitted by catalog, world kind, task, and authorizer."""
        specs: list[AuthorizedToolSpec] = []
        for tool_id in sorted(self._definitions):
            loaded = self._definitions[tool_id]
            definition = loaded.definition
            if tool_id not in context.allowed_tool_ids:
                continue
            if context.world_kind not in definition.allowed_world_kinds:
                continue
            try:
                authorized = self._authorizer(definition, context) is True
            except Exception:
                authorized = False
            if not authorized:
                continue
            schema = loaded.input_validator.schema
            properties = (
                schema.get("properties", {}) if isinstance(schema, Mapping) else {}
            )
            raw_input_schema = (
                properties.get("input", {}) if isinstance(properties, Mapping) else {}
            )
            input_schema = (
                deepcopy(raw_input_schema)
                if isinstance(raw_input_schema, Mapping)
                else {}
            )
            specs.append(
                AuthorizedToolSpec(
                    tool_id=tool_id,
                    description=definition.description,
                    authority=definition.authority,
                    input_schema=input_schema,
                )
            )
        return tuple(specs)

    async def dispatch(
        self, raw_invocation: Mapping[str, Any], context: ToolContext
    ) -> ToolResult:
        tool_id = raw_invocation.get("tool_id")
        if not isinstance(tool_id, str) or tool_id not in self._definitions:
            raise ToolDispatchError(ToolResultStatus.INVALID_ARGUMENT, "UNKNOWN_TOOL")
        loaded = self._definitions[tool_id]
        definition = loaded.definition
        errors = sorted(
            loaded.input_validator.iter_errors(raw_invocation),
            key=lambda error: (list(error.absolute_path), error.validator or ""),
        )
        if errors:
            raise ToolDispatchError(
                ToolResultStatus.INVALID_ARGUMENT, "INVALID_TOOL_INVOCATION"
            )
        invocation_id = raw_invocation.get("invocation_id")
        try:
            UUID(str(invocation_id))
        except (ValueError, TypeError, AttributeError):
            raise ToolDispatchError(
                ToolResultStatus.INVALID_ARGUMENT, "INVALID_INVOCATION_ID"
            ) from None

        invocation = ToolInvocation(
            tool_id=tool_id,
            tool_version=definition.version,
            invocation_id=str(invocation_id),
            world_id=str(raw_invocation["world_id"]),
            authority=definition.authority,
            input=dict(raw_invocation["input"]),
        )
        if invocation.world_id != context.world_id:
            raise ToolDispatchError(
                ToolResultStatus.UNAUTHORIZED, "WORLD_SCOPE_MISMATCH"
            )
        if tool_id == "ai.recovery.propose":
            self._validate_proposal_request_context(invocation, context)
        if context.world_kind not in definition.allowed_world_kinds:
            raise ToolDispatchError(
                ToolResultStatus.UNAUTHORIZED, "WORLD_KIND_NOT_ALLOWED"
            )
        if tool_id not in context.allowed_tool_ids:
            raise ToolDispatchError(
                ToolResultStatus.UNAUTHORIZED, "TOOL_NOT_ALLOWED_FOR_TASK"
            )
        try:
            authorized = self._authorizer(definition, context)
        except Exception:
            # Authorization outages fail closed and must not leak backend details.
            raise ToolDispatchError(
                ToolResultStatus.UNAUTHORIZED, "POLICY_UNAVAILABLE"
            ) from None
        if not authorized:
            raise ToolDispatchError(ToolResultStatus.UNAUTHORIZED, "POLICY_DENIED")
        handler = self._handlers.get(tool_id)
        if handler is None:
            return self._result(
                invocation,
                ToolHandlerResult(
                    ToolResultStatus.DEPENDENCY_UNAVAILABLE,
                    error_code="TOOL_BACKEND_UNAVAILABLE",
                ),
            )

        try:
            handler_result = await asyncio.wait_for(
                handler(invocation, context), timeout=definition.timeout_seconds
            )
        except TimeoutError:
            handler_result = ToolHandlerResult(
                ToolResultStatus.TIMEOUT, error_code="TOOL_TIMEOUT"
            )
        except ToolFailure as failure:
            handler_result = ToolHandlerResult(failure.status, error_code=failure.code)
        except Exception:
            # Handler exception text can contain payloads or credentials.
            handler_result = ToolHandlerResult(
                ToolResultStatus.FAILED, error_code="TOOL_HANDLER_FAILED"
            )
        return self._result(invocation, handler_result, loaded.output_validator)

    @staticmethod
    def _validate_proposal_request_context(
        invocation: ToolInvocation, context: ToolContext
    ) -> None:
        proposal_context = context.proposal_context
        if proposal_context is None:
            raise ToolDispatchError(
                ToolResultStatus.INVALID_ARGUMENT, "PROPOSAL_CONTEXT_REQUIRED"
            )
        if context.actor_context is None:
            raise ToolDispatchError(
                ToolResultStatus.UNAUTHORIZED, "ACTOR_CONTEXT_REQUIRED"
            )
        input_refs = invocation.input.get("evidence_refs")
        if (
            invocation.input.get("action_kind") != proposal_context.action_kind
            or invocation.input.get("base_revision") != proposal_context.base_revision
            or not isinstance(input_refs, list)
            or len(input_refs) != len(set(input_refs))
            or tuple(sorted(input_refs)) != proposal_context.evidence_refs
        ):
            raise ToolDispatchError(
                ToolResultStatus.INVALID_ARGUMENT, "PROPOSAL_CONTEXT_MISMATCH"
            )

    def _result(
        self,
        invocation: ToolInvocation,
        handler_result: ToolHandlerResult,
        output_validator: Draft202012Validator | BoundaryValidator | None = None,
    ) -> ToolResult:
        try:
            status = ToolResultStatus(handler_result.status)
        except (TypeError, ValueError):
            handler_result = ToolHandlerResult(
                ToolResultStatus.FAILED, error_code="TOOL_FAILURE_UNCLASSIFIED"
            )
            status = handler_result.status

        if status in _ERROR_STATUSES:
            # Backend error payloads can contain sensitive data; expose only a
            # stable status and a constrained code.
            error_code = handler_result.error_code
            handler_result = ToolHandlerResult(
                status,
                error_code=(
                    error_code
                    if isinstance(error_code, str)
                    and _ERROR_CODE_PATTERN.fullmatch(error_code)
                    else "TOOL_FAILURE_UNCLASSIFIED"
                ),
            )
        elif handler_result.error_code is not None:
            handler_result = ToolHandlerResult(status, handler_result.payload)

        if status in _PAYLOAD_REQUIRED and handler_result.payload is None:
            handler_result = ToolHandlerResult(
                ToolResultStatus.FAILED, error_code="TOOL_OUTPUT_MISSING"
            )
            status = handler_result.status
        if handler_result.payload is not None:
            try:
                if output_validator is None:
                    raise ValueError("output validator is required")
                if isinstance(output_validator, BoundaryValidator):
                    output_validator.validate(handler_result.payload, role="producer")
                else:
                    output_validator.validate(handler_result.payload)
                self._validate_result_binding(invocation, handler_result.payload)
            except (ContractViolation, ValidationError, ValueError, TypeError):
                handler_result = ToolHandlerResult(
                    ToolResultStatus.FAILED, error_code="INVALID_TOOL_OUTPUT"
                )
                status = handler_result.status
        if status in _ERROR_STATUSES and not handler_result.error_code:
            handler_result = ToolHandlerResult(
                ToolResultStatus.FAILED, error_code="TOOL_FAILURE_UNCLASSIFIED"
            )
            status = handler_result.status
        result = ToolResult(
            tool_id=invocation.tool_id,
            tool_version=invocation.tool_version,
            invocation_id=invocation.invocation_id,
            world_id=invocation.world_id,
            status=status,
            payload=handler_result.payload,
            error_code=handler_result.error_code,
        )
        try:
            self._result_validator.validate(result.as_dict())
        except ValidationError:
            # Keep malformed backend results inside the declared response
            # envelope instead of letting handler data escape the boundary.
            result = ToolResult(
                tool_id=invocation.tool_id,
                tool_version=invocation.tool_version,
                invocation_id=invocation.invocation_id,
                world_id=invocation.world_id,
                status=ToolResultStatus.FAILED,
                error_code="INVALID_TOOL_RESULT",
            )
            self._result_validator.validate(result.as_dict())
        return result

    @staticmethod
    def _validate_result_binding(
        invocation: ToolInvocation, payload: Mapping[str, Any]
    ) -> None:
        output_world = payload.get("world_id")
        if invocation.tool_id == "ai.recovery.propose" and (
            output_world != invocation.world_id
        ):
            raise ValueError("proposal result world mismatch")
        if output_world is not None and output_world != invocation.world_id:
            raise ValueError("tool result world mismatch")
        if invocation.tool_id == "core.order.read":
            order = payload.get("order")
            if not isinstance(order, Mapping) or order.get(
                "id"
            ) != invocation.input.get("order_id"):
                raise ValueError("Core query result does not match request")
        if invocation.tool_id == "ai.recovery.propose":
            if payload.get("base_revision") != invocation.input.get("base_revision"):
                raise ValueError("proposal result revision mismatch")
            output_refs = payload.get("evidence_refs")
            input_refs = invocation.input.get("evidence_refs")
            if (
                not isinstance(output_refs, list)
                or not isinstance(input_refs, list)
                or len(output_refs) != len(set(output_refs))
                or tuple(sorted(output_refs)) != tuple(sorted(input_refs))
            ):
                raise ValueError("proposal result evidence mismatch")


def sha256_file(path: Path) -> str:
    """Small helper used by catalog maintenance tests and evidence scripts."""
    return hashlib.sha256(path.read_bytes()).hexdigest()
