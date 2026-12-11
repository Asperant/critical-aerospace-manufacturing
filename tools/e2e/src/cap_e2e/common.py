"""Shared result vocabulary, canonical JSON and schema checks."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from collections.abc import Mapping
from enum import StrEnum
from importlib import resources
from pathlib import Path
from typing import Any, cast

import jsonschema
from cap_release.manifest import SECRET_KEY

REDACTED = "[REDACTED]"


class Status(StrEnum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNAVAILABLE = "UNAVAILABLE"
    NOT_EXECUTED = "NOT_EXECUTED"


class HarnessError(Exception):
    """An input the harness cannot accept. Messages never carry values."""


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def canonical(value: Any) -> bytes:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        raise HarnessError(f"unreadable JSON: {path.name}") from None
    if not isinstance(value, dict):
        raise HarnessError(f"not a JSON object: {path.name}")
    return cast("dict[str, Any]", value)


def schema_errors(schema: Mapping[str, Any], instance: object) -> list[str]:
    """Paths and keywords that fail; never the offending values."""
    validator: Any = jsonschema.Draft202012Validator(schema)
    return sorted(
        f"{'/'.join(str(p) for p in error.absolute_path) or '$'}: {error.validator}"
        for error in validator.iter_errors(instance)
    )


def own_schema(name: str) -> dict[str, Any]:
    text = resources.files("cap_e2e").joinpath("schemas", name).read_text("utf-8")
    return cast("dict[str, Any]", json.loads(text))


def redact(value: Any) -> Any:
    """Replace every value held under a secret-looking key."""
    if isinstance(value, Mapping):
        items = cast("Mapping[str, Any]", value)
        return {
            key: REDACTED
            if SECRET_KEY.search(key) and not key.endswith("_ref")
            else redact(item)
            for key, item in items.items()
        }
    if isinstance(value, list | tuple):
        return [redact(item) for item in cast("list[Any]", value)]
    return value
