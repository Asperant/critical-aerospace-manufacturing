"""REAL Qdrant: RAG writer and retrieval keys are separated (WP-SEC-002, TEST-SEC-002-007).

Run after ``infra/compose/stack.sh up`` (an ``ai`` or ``platform`` profile) with
its ``env`` output exported. The API key indexes and rebuilds the retrieval
projection; the read-only key can only read and search; no key gets nothing.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

pytestmark = pytest.mark.integration


def required(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        pytest.fail(
            f"{name} is not set: run infra/compose/stack.sh up and export its env"
        )
    return value


def call(method: str, path: str, key: str | None, body: Any = None) -> int:
    headers = {"Content-Type": "application/json"}
    if key is not None:
        headers["api-key"] = key
    request = urllib.request.Request(
        required("CAP_QDRANT_URL") + path,
        data=None if body is None else json.dumps(body).encode(),
        method=method,
        headers=headers,
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return response.status
    except urllib.error.HTTPError as error:
        return error.code


@pytest.fixture
def collection() -> Iterator[str]:
    name = f"cap-sec002-{uuid.uuid4().hex[:12]}"
    writer = required("CAP_QDRANT_API_KEY")
    assert (
        call(
            "PUT",
            f"/collections/{name}",
            writer,
            {"vectors": {"size": 2, "distance": "Cosine"}},
        )
        == 200
    )
    body = {"points": [{"id": 1, "vector": [0.1, 0.2], "payload": {"chunk": "c1"}}]}
    assert call("PUT", f"/collections/{name}/points?wait=true", writer, body) == 200
    yield name
    assert call("DELETE", f"/collections/{name}", writer) == 200


def test_keys_are_distinct() -> None:
    assert required("CAP_QDRANT_READ_API_KEY") != required("CAP_QDRANT_API_KEY")


def test_no_key_gets_nothing(collection: str) -> None:
    assert call("GET", "/collections", None) == 401
    assert (
        call(
            "POST",
            f"/collections/{collection}/points/query",
            None,
            {"query": [0.1, 0.2]},
        )
        == 401
    )


def test_read_only_key_reads_and_searches(collection: str) -> None:
    reader = required("CAP_QDRANT_READ_API_KEY")
    assert call("GET", "/collections", reader) == 200
    assert call("GET", f"/collections/{collection}", reader) == 200
    assert (
        call(
            "POST",
            f"/collections/{collection}/points/query",
            reader,
            {"query": [0.1, 0.2], "limit": 1},
        )
        == 200
    )
    assert (
        call("POST", f"/collections/{collection}/points/scroll", reader, {"limit": 1})
        == 200
    )


@pytest.mark.parametrize(
    ("method", "suffix", "body"),
    [
        ("PUT", "", {"vectors": {"size": 2, "distance": "Cosine"}}),
        ("PUT", "/points?wait=true", {"points": [{"id": 2, "vector": [0.3, 0.4]}]}),
        ("POST", "/points/delete?wait=true", {"points": [1]}),
        (
            "POST",
            "/points/payload?wait=true",
            {"payload": {"chunk": "forged"}, "points": [1]},
        ),
        ("DELETE", "", None),
        ("POST", "/snapshots", None),
    ],
)
def test_read_only_key_cannot_change_the_projection(
    collection: str, method: str, suffix: str, body: Any
) -> None:
    target = (
        f"/collections/{collection}{suffix}"
        if suffix or method != "PUT"
        else f"/collections/{collection}-new"
    )
    assert call(method, target, required("CAP_QDRANT_READ_API_KEY"), body) == 403
