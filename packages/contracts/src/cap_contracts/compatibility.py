"""Pure, conservative contract comparison; no file, broker or registry mutation.

Only optional property additions are proven compatible. Other supported schema
changes are conservatively breaking. Unsupported constructs are unverifiable even
when unchanged: equality alone cannot prove reference or vocabulary semantics.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from .errors import ContractError
from .references import resolve_references
from .registry import ContractDeclaration, FileRef, load_schema
from .versioning import is_later_major, parse_contract_id

# This is deliberately a bounded subset, not a general JSON Schema implication solver.
_MAPS = {"properties"}
_CHILDREN = {"items", "if", "then", "else"}
_SCHEMA_LISTS = {"allOf"}
# The current RCA schema uses only these exact, standard instance formats.
# Other formats stay unverifiable until the contract validator owns their semantics.
_FORMATS = {"date-time", "uuid"}
_KEYWORDS = {
    "$schema",
    "$id",
    "type",
    "properties",
    "required",
    "allOf",
    "if",
    "then",
    "else",
    "additionalProperties",
    "items",
    "format",
    "enum",
    "const",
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
    "minProperties",
    "maxProperties",
    "title",
    "description",
    "default",
    "examples",
    "readOnly",
    "writeOnly",
    "deprecated",
}
_ANNOTATIONS = {
    "$schema",
    "$id",
    "title",
    "description",
    "default",
    "examples",
    "readOnly",
    "writeOnly",
    "deprecated",
}
_DIALECT = "https://json-schema.org/draft/2020-12/schema"


@dataclass(frozen=True)
class CompatibilityResult:
    breaking: tuple[str, ...] = ()
    unverifiable: tuple[str, ...] = ()

    @property
    def compatible(self) -> bool:
        """True only when compatibility was positively established."""
        return not self.breaking and not self.unverifiable


def _pointer(path: str, part: str) -> str:
    return path + "/" + part.replace("~", "~0").replace("/", "~1")


def _supported(schema: Any, path: str, issues: list[str]) -> None:
    if not isinstance(schema, dict):
        issues.append(f"{path}: schema object required")
        return
    if not all(isinstance(key, str) for key in schema):
        issues.append(f"{path}: non-string schema keyword")
        return
    for key in sorted(set(schema) - _KEYWORDS):
        issues.append(f"{_pointer(path, key)}: unsupported keyword")
    if "$schema" in schema and schema["$schema"] != _DIALECT:
        issues.append(f"{path}: unsupported dialect")
    # const/enum constrain the instance type themselves.  Existing v1 event
    # schemas use those valid JSON-Schema forms without repeating `type`; do
    # not make that historical, compatible shape unverifiable.
    if (
        "type" not in schema
        and "const" not in schema
        and "enum" not in schema
        and not (set(schema) - _ANNOTATIONS)
    ):
        issues.append(f"{path}: explicit type required")
    if "format" in schema and (
        not isinstance(schema["format"], str) or schema["format"] not in _FORMATS
    ):
        issues.append(f"{_pointer(path, 'format')}: unsupported format")
    for name in schema.get("required", []):
        if name not in schema.get("properties", {}):
            issues.append(f"{path}: required field lacks a property schema")
    if isinstance(schema.get("additionalProperties"), dict):
        issues.append(f"{path}: schema-valued additionalProperties unsupported")
    for key in _MAPS:
        for name, child in schema.get(key, {}).items():
            _supported(child, _pointer(_pointer(path, key), name), issues)
    for key in _CHILDREN & schema.keys():
        _supported(schema[key], _pointer(path, key), issues)
    for key in _SCHEMA_LISTS & schema.keys():
        branches = schema[key]
        if not isinstance(branches, list):
            issues.append(f"{_pointer(path, key)}: schema list required")
            continue
        for index, child in enumerate(branches):
            child_path = _pointer(_pointer(path, key), str(index))
            # Support the RCA schema's conditional conjunctions only. The
            # resolver also emits allOf for $ref siblings, whose scope remains
            # intentionally unverifiable here.
            if not isinstance(child, dict) or not set(child) & {
                "if",
                "then",
                "else",
            }:
                issues.append(f"{child_path}: unsupported allOf branch")
                continue
            if set(child) - {"if", "then", "else", "title", "description"}:
                issues.append(f"{child_path}: unsupported conditional conjunction")
                continue
            _supported(child, child_path, issues)


def _compare(
    old: dict[str, Any], new: dict[str, Any], path: str, changes: list[str]
) -> None:
    for key in sorted((old.keys() | new.keys()) - _MAPS - _CHILDREN - {"required"}):
        if (key in old) != (key in new) or json.dumps(
            old.get(key), sort_keys=True
        ) != json.dumps(new.get(key), sort_keys=True):
            changes.append(f"{_pointer(path, key)}: value or semantics changed")
    if set(old.get("required", [])) != set(new.get("required", [])):
        changes.append(f"{path}/required: required fields changed")
    old_props, new_props = old.get("properties", {}), new.get("properties", {})
    for name in sorted(old_props.keys() | new_props.keys()):
        child_path = _pointer(_pointer(path, "properties"), name)
        if name not in new_props:
            changes.append(f"{child_path}: field removed")
        elif name not in old_props:
            if name in new.get("required", []):
                changes.append(f"{child_path}: required field added")
        else:
            _compare(old_props[name], new_props[name], child_path, changes)
    for key in sorted(_CHILDREN & (old.keys() | new.keys())):
        child_path = _pointer(path, key)
        if key not in old or key not in new:
            changes.append(f"{child_path}: schema added or removed")
        else:
            _compare(old[key], new[key], child_path, changes)


def _effective(schema: Any) -> Any:
    """Drop resolved definition containers; flatten only unambiguous conjunctions.

    Literal annotations/enum/const values are never traversed as schema nodes.
    Only annotation siblings can be flattened: moving validation keywords could
    change adjacency semantics (for example additionalProperties vs properties).
    """
    if not isinstance(schema, dict):
        return schema
    result = {
        key: value
        for key, value in schema.items()
        if key not in {"$defs", "definitions"}
    }
    for key in _MAPS & result.keys():
        result[key] = {name: _effective(child) for name, child in result[key].items()}
    for key in _CHILDREN & result.keys():
        result[key] = _effective(result[key])
    for key in _SCHEMA_LISTS & result.keys():
        result[key] = [_effective(child) for child in result[key]]
    branches = result.get("allOf")
    if isinstance(branches, list) and len(branches) == 1:
        child = _effective(branches[0])
        siblings = {key: value for key, value in result.items() if key != "allOf"}
        if (
            isinstance(child, dict)
            and siblings.keys() <= _ANNOTATIONS
            and all(
                json.dumps(child[key], sort_keys=True)
                == json.dumps(siblings[key], sort_keys=True)
                for key in child.keys() & siblings.keys()
            )
        ):
            return {**child, **siblings}
    return result


def _compare_documents(
    old: object, new: object, *, resolve: bool
) -> CompatibilityResult:
    issues: list[str] = []
    effective: list[dict[str, Any]] = []
    for label, schema in (("old", old), ("new", new)):
        if not isinstance(schema, dict):
            issues.append(f"{label}: schema object required")
            continue
        try:
            json.dumps(schema, sort_keys=True, allow_nan=False)
            Draft202012Validator.check_schema(schema)
            expanded = resolve_references(schema) if resolve else schema
            Draft202012Validator.check_schema(expanded)
            shape = _effective(expanded)
            Draft202012Validator.check_schema(shape)
            _supported(shape, label, issues)
            effective.append(shape)
        except ContractError as error:
            issues.append(f"{label}: {error.code}")
        except (SchemaError, TypeError, ValueError, RecursionError):
            issues.append(f"{label}: invalid JSON Schema")
    if issues:
        return CompatibilityResult(unverifiable=tuple(sorted(issues)))
    changes: list[str] = []
    _compare(effective[0], effective[1], "", changes)
    return CompatibilityResult(breaking=tuple(changes))


def compare_schemas(old: object, new: object) -> CompatibilityResult:
    """Compare effective shapes after offline internal-reference resolution.

    File references require compare_schema_files with explicit path/hash pins.
    This remains a structural policy check; consumer tests remain required.
    Changed semantic annotations are breaking; no meaning is inferred from prose.
    """
    return _compare_documents(old, new, resolve=True)


def compare_schema_files(
    old: FileRef,
    new: FileRef,
    *,
    old_repo_root: Path,
    new_repo_root: Path,
    old_schema_refs: tuple[FileRef, ...] = (),
    new_schema_refs: tuple[FileRef, ...] = (),
) -> CompatibilityResult:
    """Resolve separately pinned old/new package schemas, then compare shapes.

    Uses the existing loader's approval, containment, hash and cycle checks.
    Any loading failure is unverifiable, never proof of compatibility.
    """
    issues: list[str] = []
    documents: list[dict[str, Any]] = []
    for label, ref, root, pins in (
        ("old", old, old_repo_root, old_schema_refs),
        ("new", new, new_repo_root, new_schema_refs),
    ):
        try:
            documents.append(load_schema(ref, root, schema_refs=pins))
        except ContractError as error:
            issues.append(f"{label}: {error.code}")
    if issues:
        return CompatibilityResult(unverifiable=tuple(issues))
    return _compare_documents(documents[0], documents[1], resolve=False)


def compare_contracts(
    old: ContractDeclaration,
    new: ContractDeclaration,
    *,
    old_output_schema: object,
    new_output_schema: object,
    old_input_schema: object = None,
    new_input_schema: object = None,
) -> CompatibilityResult:
    """Compare declarations and already loaded schema documents without I/O.

    Callers load/hash-verify documents with the existing registry primitives.
    Version bumps never hide a breaking change. File paths, hashes, fixtures,
    consumers and deprecation are catalog metadata, not schema compatibility proof.
    """
    breaking: list[str] = []
    unknown: list[str] = []
    if old.parsed_id.family != new.parsed_id.family or new.version < old.version:
        unknown.append("contract_id: unrelated family or reversed versions")
    for field in (
        "semantic_owner",
        "canonical_producer",
        "authority_level",
        "contract_type",
        "sync_semantics",
        "security_classification",
        "purpose",
        "semantics",
        "name",
    ):
        if getattr(old, field) != getattr(new, field):
            breaking.append(f"{field}: authority or semantics changed")
    for label, old_ref, new_ref, before, after in (
        (
            "output",
            old.output_schema,
            new.output_schema,
            old_output_schema,
            new_output_schema,
        ),
        (
            "input",
            old.input_schema,
            new.input_schema,
            old_input_schema,
            new_input_schema,
        ),
    ):
        if (old_ref is None) != (new_ref is None):
            breaking.append(f"{label}: schema presence changed")
        if (old_ref is None) != (before is None) or (new_ref is None) != (
            after is None
        ):
            unknown.append(f"{label}: schema document/declaration mismatch")
        elif before is not None and after is not None:
            result = compare_schemas(before, after)
            breaking.extend(f"{label}{item}" for item in result.breaking)
            unknown.extend(f"{label}: {item}" for item in result.unverifiable)
    return CompatibilityResult(tuple(breaking), tuple(unknown))


def enforce_version_policy(old_id: str, new_id: str, compatibility: object) -> None:
    """Raise ContractError unless compatibility permits this family/version change.

    Any higher major can carry a verified breaking change. Unknown or malformed
    results never pass, even with a major increase. Deprecation target existence
    and later-major/same-family checks remain enforced separately by Registry.
    This check performs no I/O, deprecation updates or registry mutation.
    """
    old, new = parse_contract_id(old_id), parse_contract_id(new_id)
    if old.family != new.family:
        raise ContractError(
            "CONTRACT_FAMILY_MISMATCH", "versions must share one family"
        )
    if new.major < old.major:
        raise ContractError("VERSION_ROLLBACK", "major version cannot decrease")
    if not isinstance(compatibility, CompatibilityResult):
        raise ContractError("COMPATIBILITY_UNVERIFIABLE", "detector result required")
    if (
        any(
            not isinstance(reasons, tuple)
            or any(
                not isinstance(reason, str) or not reason.strip() for reason in reasons
            )
            for reasons in (compatibility.breaking, compatibility.unverifiable)
        )
        or compatibility.unverifiable
    ):
        raise ContractError(
            "COMPATIBILITY_UNVERIFIABLE", "compatibility is not verified"
        )
    if compatibility.breaking and not is_later_major(old, new):
        raise ContractError(
            "BREAKING_CHANGE_REQUIRES_MAJOR", "breaking change needs a higher major"
        )
