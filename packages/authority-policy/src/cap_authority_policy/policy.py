"""Versioned policy loading and deterministic governed-action classification.

This module decides required authority only. It has no identity, persistence,
approval, command, or execution capabilities. Its context must be assembled by
the trusted Automation boundary from canonical state and Action Catalog data.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from importlib.resources import files
from types import MappingProxyType
from typing import Any


class AuthorityLevel(StrEnum):
    L0 = "L0"
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"


class Decision(StrEnum):
    AUTO_ALLOWED = "AUTO_ALLOWED"
    HUMAN_REQUIRED = "HUMAN_REQUIRED"
    DUAL_APPROVAL_REQUIRED = "DUAL_APPROVAL_REQUIRED"
    DENIED = "DENIED"
    BREAK_GLASS_ONLY = "BREAK_GLASS_ONLY"


class WorldType(StrEnum):
    PRIMARY = "PRIMARY"
    COUNTERFACTUAL = "COUNTERFACTUAL"
    SYNTHETIC = "SYNTHETIC"


_LEVEL2_GATES = (
    "scope_bounded",
    "validation_deterministic",
    "state_fresh",
    "preconditions_explicit",
    "impact_acceptable",
    "policy_preapproved",
    "auditable",
)
_CONTEXT_FIELDS = frozenset(
    {
        "action_id",
        "action_version",
        "policy_version",
        "world_id",
        "world_type",
        "variant",
        *_LEVEL2_GATES,
        "trigger_fact_verified",
    }
)
_VALID_DECISIONS = frozenset(Decision)
_VALID_LEVELS = frozenset(AuthorityLevel)


@dataclass(frozen=True, slots=True)
class EvaluationContext:
    """Trusted, typed context; proposal prose and model output are not fields."""

    action_id: str
    action_version: int
    policy_version: str
    world_id: str
    world_type: WorldType
    variant: str | None
    scope_bounded: bool
    validation_deterministic: bool
    state_fresh: bool
    preconditions_explicit: bool
    impact_acceptable: bool
    policy_preapproved: bool
    auditable: bool
    trigger_fact_verified: bool

    @classmethod
    def from_mapping(cls, value: object) -> EvaluationContext:
        if not isinstance(value, Mapping) or set(value) != _CONTEXT_FIELDS:
            raise ValueError("POLICY_CONTEXT_INVALID")

        for field in ("action_id", "policy_version", "world_id"):
            item = value[field]
            if (
                not isinstance(item, str)
                or not item
                or item != item.strip()
                or item.upper()
                in {"UNKNOWN", "UNVERIFIABLE", "TBD", "TBD_BY_IMPLEMENTATION"}
            ):
                raise ValueError("POLICY_CONTEXT_INVALID")
        action_version = value["action_version"]
        if type(action_version) is not int or action_version < 1:
            raise ValueError("POLICY_CONTEXT_INVALID")
        variant = value["variant"]
        if variant is not None and (
            not isinstance(variant, str)
            or not variant
            or variant != variant.strip()
            or not variant.replace("_", "").isalnum()
            or variant.upper() != variant
        ):
            raise ValueError("POLICY_CONTEXT_INVALID")
        if any(
            type(value[field]) is not bool
            for field in (*_LEVEL2_GATES, "trigger_fact_verified")
        ):
            raise ValueError("POLICY_CONTEXT_INVALID")
        try:
            world_type = WorldType(value["world_type"])
        except (TypeError, ValueError):
            raise ValueError("POLICY_CONTEXT_INVALID") from None

        return cls(
            action_id=value["action_id"],
            action_version=action_version,
            policy_version=value["policy_version"],
            world_id=value["world_id"],
            world_type=world_type,
            variant=variant,
            scope_bounded=value["scope_bounded"],
            validation_deterministic=value["validation_deterministic"],
            state_fresh=value["state_fresh"],
            preconditions_explicit=value["preconditions_explicit"],
            impact_acceptable=value["impact_acceptable"],
            policy_preapproved=value["policy_preapproved"],
            auditable=value["auditable"],
            trigger_fact_verified=value["trigger_fact_verified"],
        )


@dataclass(frozen=True, slots=True)
class PolicyResult:
    action_id: str | None
    policy_id: str
    policy_version: str
    authority_level: AuthorityLevel | None
    decision: Decision
    reason_code: str
    variant: str | None = None
    hard_human_required: bool = False
    dual_approval_required: bool = False
    required_approver_roles: tuple[str, ...] = ()
    required_approval_count: int | None = None


class PolicyArtifactError(ValueError):
    """The policy artifact is missing, malformed, or internally inconsistent."""


def _require_text(value: object) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and value == value.strip()
        and value.upper()
        not in {"UNKNOWN", "UNVERIFIABLE", "TBD", "TBD_BY_IMPLEMENTATION"}
    )


def _freeze(value: Any) -> Any:
    if isinstance(value, Mapping):
        return MappingProxyType({key: _freeze(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    return value


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise PolicyArtifactError("AUTHORITY_POLICY_DUPLICATE_KEY")
        result[key] = value
    return result


def _load_default_artifact() -> object:
    artifact = files("cap_authority_policy").joinpath(
        "data", "authority-policy.v1.json"
    )
    return json.loads(
        artifact.read_text(encoding="utf-8"), object_pairs_hook=_unique_object
    )


class AuthorityPolicy:
    """A read-only, version-bound evaluator over a closed action mapping."""

    __slots__ = (
        "policy_id",
        "policy_version",
        "_levels",
        "_classifications",
        "_actions",
    )

    def __setattr__(self, name: str, value: object) -> None:
        if hasattr(self, name):
            raise AttributeError("AuthorityPolicy is immutable")
        object.__setattr__(self, name, value)

    def __init__(self, value: object) -> None:
        if not isinstance(value, Mapping) or set(value) != {
            "schema_version",
            "policy_id",
            "policy_version",
            "source_refs",
            "levels",
            "classifications",
            "actions",
        }:
            raise PolicyArtifactError("AUTHORITY_POLICY_INVALID")
        if (
            value["schema_version"] != "cap-authority-policy/v1"
            or not _require_text(value["policy_id"])
            or not _require_text(value["policy_version"])
            or not isinstance(value["source_refs"], list)
            or not value["source_refs"]
            or any(not _require_text(ref) for ref in value["source_refs"])
        ):
            raise PolicyArtifactError("AUTHORITY_POLICY_INVALID")
        self.policy_id = value["policy_id"]
        self.policy_version = value["policy_version"]
        self._levels = self._validate_levels(value["levels"])
        self._classifications = self._validate_classifications(value["classifications"])
        self._actions = self._validate_actions(value["actions"])

    @classmethod
    def load_default(cls) -> AuthorityPolicy:
        try:
            return cls(_load_default_artifact())
        except PolicyArtifactError:
            raise
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise PolicyArtifactError("AUTHORITY_POLICY_UNAVAILABLE") from exc

    @property
    def levels(self) -> Mapping[str, Mapping[str, str]]:
        return self._levels

    @property
    def classifications(self) -> Mapping[str, Mapping[str, Any]]:
        return self._classifications

    @property
    def action_ids(self) -> frozenset[str]:
        return frozenset(self._actions)

    def evaluate(
        self, context: EvaluationContext | Mapping[str, object]
    ) -> PolicyResult:
        """Return one deterministic authority outcome; never executes an action."""
        try:
            if isinstance(context, EvaluationContext):
                context = {field: getattr(context, field) for field in _CONTEXT_FIELDS}
            evaluation = EvaluationContext.from_mapping(context)
        except (TypeError, ValueError):
            return self._denied(None, "POLICY_CONTEXT_INVALID")

        action = self._actions.get(evaluation.action_id)
        if action is None:
            return self._denied(evaluation.action_id, "ACTION_NOT_CATALOGUED")
        if evaluation.action_version != action["action_version"]:
            return self._denied(evaluation.action_id, "ACTION_VERSION_MISMATCH")
        if evaluation.policy_version != self.policy_version:
            return self._denied(evaluation.action_id, "POLICY_VERSION_MISMATCH")
        if evaluation.world_type.value not in action["allowed_world_types"]:
            return self._denied(evaluation.action_id, "WORLD_NOT_ALLOWED")

        variant_name = evaluation.variant or action["default_variant"]
        variant = action["variants"].get(variant_name)
        if variant is None:
            return self._denied(evaluation.action_id, "ACTION_VARIANT_UNSUPPORTED")

        # Correctness and trustworthy policy context are prerequisites for every
        # outcome. A human approval cannot make stale or unvalidated state safe.
        if not evaluation.policy_preapproved:
            return self._denied(evaluation.action_id, "POLICY_NOT_PREAPPROVED")
        if not evaluation.state_fresh:
            return self._denied(evaluation.action_id, "STATE_NOT_FRESH")
        if not evaluation.validation_deterministic:
            return self._denied(evaluation.action_id, "VALIDATION_NOT_DETERMINISTIC")
        if not evaluation.preconditions_explicit:
            return self._denied(evaluation.action_id, "PRECONDITIONS_NOT_EXPLICIT")
        if not evaluation.auditable:
            return self._denied(evaluation.action_id, "EXECUTION_NOT_AUDITABLE")
        if (
            variant["requires_verified_trigger_fact"]
            and not evaluation.trigger_fact_verified
        ):
            return self._denied(evaluation.action_id, "TRIGGER_FACT_UNVERIFIED")
        if variant["requires_level2_eligibility"] and not all(
            getattr(evaluation, gate) for gate in _LEVEL2_GATES
        ):
            return self._denied(evaluation.action_id, "LEVEL2_ELIGIBILITY_FAILED")

        return PolicyResult(
            action_id=evaluation.action_id,
            policy_id=self.policy_id,
            policy_version=self.policy_version,
            authority_level=AuthorityLevel(variant["authority_level"]),
            decision=Decision(variant["decision"]),
            reason_code="POLICY_CLASSIFIED",
            variant=variant_name,
            hard_human_required=variant["hard_human_required"],
            dual_approval_required=variant["dual_approval_required"],
            required_approver_roles=tuple(variant.get("required_approver_roles", ())),
            required_approval_count=variant.get("required_approval_count"),
        )

    def _denied(self, action_id: str | None, reason_code: str) -> PolicyResult:
        return PolicyResult(
            action_id=action_id,
            policy_id=self.policy_id,
            policy_version=self.policy_version,
            authority_level=None,
            decision=Decision.DENIED,
            reason_code=reason_code,
        )

    @staticmethod
    def _validate_levels(value: object) -> Mapping[str, Mapping[str, str]]:
        if not isinstance(value, Mapping) or set(value) != {
            level.value for level in AuthorityLevel
        }:
            raise PolicyArtifactError("AUTHORITY_POLICY_LEVELS_INVALID")
        parsed: dict[str, Mapping[str, str]] = {}
        for level, raw in value.items():
            if (
                not isinstance(raw, Mapping)
                or set(raw) != {"name", "execution_mode"}
                or not _require_text(raw["name"])
                or not _require_text(raw["execution_mode"])
            ):
                raise PolicyArtifactError("AUTHORITY_POLICY_LEVELS_INVALID")
            parsed[level] = MappingProxyType(dict(raw))
        return MappingProxyType(parsed)

    @staticmethod
    def _validate_classifications(value: object) -> Mapping[str, Mapping[str, Any]]:
        if not isinstance(value, Mapping) or not value:
            raise PolicyArtifactError("AUTHORITY_POLICY_CLASSIFICATIONS_INVALID")
        parsed: dict[str, Mapping[str, Any]] = {}
        for name, raw in value.items():
            if not _require_text(name) or not isinstance(raw, Mapping):
                raise PolicyArtifactError("AUTHORITY_POLICY_CLASSIFICATIONS_INVALID")
            if not set(raw).issubset(
                {
                    "authority_levels",
                    "decision",
                    "description",
                    "hard_human_required",
                    "action_catalog_status",
                }
            ):
                raise PolicyArtifactError("AUTHORITY_POLICY_CLASSIFICATIONS_INVALID")
            levels = raw.get("authority_levels")
            decision = raw.get("decision")
            if (
                not isinstance(levels, list)
                or not levels
                or any(
                    level not in {item.value for item in AuthorityLevel}
                    for level in levels
                )
                or decision not in {item.value for item in Decision}
                or not _require_text(raw.get("description", ""))
            ):
                raise PolicyArtifactError("AUTHORITY_POLICY_CLASSIFICATIONS_INVALID")
            if (
                "hard_human_required" in raw
                and type(raw["hard_human_required"]) is not bool
            ):
                raise PolicyArtifactError("AUTHORITY_POLICY_CLASSIFICATIONS_INVALID")
            if "action_catalog_status" in raw and not _require_text(
                raw["action_catalog_status"]
            ):
                raise PolicyArtifactError("AUTHORITY_POLICY_CLASSIFICATIONS_INVALID")
            parsed[name] = _freeze(raw)
        return MappingProxyType(parsed)

    @staticmethod
    def _validate_actions(value: object) -> Mapping[str, Mapping[str, Any]]:
        if not isinstance(value, list) or not value:
            raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
        parsed: dict[str, Mapping[str, Any]] = {}
        action_fields = {
            "action_id",
            "action_version",
            "default_variant",
            "allowed_world_types",
            "variants",
        }
        variant_fields = {
            "authority_level",
            "decision",
            "hard_human_required",
            "dual_approval_required",
            "requires_level2_eligibility",
            "requires_verified_trigger_fact",
        }
        dual_approval_fields = {
            "required_approver_roles",
            "required_approval_count",
        }
        for action in value:
            if not isinstance(action, Mapping) or set(action) != action_fields:
                raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
            action_id = action["action_id"]
            action_version = action["action_version"]
            allowed_world_types = action["allowed_world_types"]
            variants = action["variants"]
            if (
                not _require_text(action_id)
                or type(action_version) is not int
                or action_version < 1
                or action_id in parsed
                or not isinstance(allowed_world_types, list)
                or not allowed_world_types
                or any(
                    world not in {item.value for item in WorldType}
                    for world in allowed_world_types
                )
                or len(set(allowed_world_types)) != len(allowed_world_types)
                or not isinstance(variants, Mapping)
                or not variants
                or action["default_variant"] not in variants
            ):
                raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
            parsed_variants: dict[str, Mapping[str, Any]] = {}
            for variant_name, variant in variants.items():
                if (
                    not _require_text(variant_name)
                    or not isinstance(variant, Mapping)
                    or not variant_fields.issubset(variant)
                    or set(variant) - variant_fields
                    not in (set(), dual_approval_fields)
                    or variant["authority_level"]
                    not in {item.value for item in AuthorityLevel}
                    or variant["decision"] not in {item.value for item in Decision}
                    or any(
                        type(variant[field]) is not bool
                        for field in (
                            "hard_human_required",
                            "dual_approval_required",
                            "requires_level2_eligibility",
                            "requires_verified_trigger_fact",
                        )
                    )
                ):
                    raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
                level = AuthorityLevel(variant["authority_level"])
                decision = Decision(variant["decision"])
                if level is AuthorityLevel.L2 and (
                    decision is not Decision.AUTO_ALLOWED
                    or not variant["requires_level2_eligibility"]
                ):
                    raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
                if variant["hard_human_required"] and decision not in {
                    Decision.HUMAN_REQUIRED,
                    Decision.DUAL_APPROVAL_REQUIRED,
                }:
                    raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
                is_dual = decision is Decision.DUAL_APPROVAL_REQUIRED
                if variant["dual_approval_required"] != is_dual:
                    raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
                if is_dual:
                    roles = variant["required_approver_roles"]
                    count = variant["required_approval_count"]
                    if (
                        not variant["hard_human_required"]
                        or not isinstance(roles, list)
                        or len(roles) != 2
                        or any(not _require_text(role) for role in roles)
                        or len(set(roles)) != len(roles)
                        or type(count) is not int
                        or count != 2
                    ):
                        raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
                elif dual_approval_fields.intersection(variant):
                    raise PolicyArtifactError("AUTHORITY_POLICY_ACTIONS_INVALID")
                parsed_variants[variant_name] = MappingProxyType(dict(variant))
            parsed[action_id] = MappingProxyType(
                {
                    "action_id": action_id,
                    "action_version": action_version,
                    "default_variant": action["default_variant"],
                    "allowed_world_types": tuple(allowed_world_types),
                    "variants": MappingProxyType(parsed_variants),
                }
            )
        return MappingProxyType(parsed)
