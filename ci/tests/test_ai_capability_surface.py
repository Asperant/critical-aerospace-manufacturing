"""WP-SEC-004: no shell or arbitrary SQL capability reachable by the AI layer."""

from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path
from typing import Any, cast

import pytest
from ai_intelligence.tool_registry import (
    ToolContext,
    ToolDispatchError,
    ToolFailure,
    ToolHandlerResult,
    ToolRegistry,
    ToolResultStatus,
    WorldKind,
)
from check_ai_capability_surface import INVENTORY, check, check_input_schema, main

ROOT = Path(__file__).resolve().parents[2]
SERVICE = Path("services/ai-intelligence/src/ai_intelligence")
RAG_REGISTRY = Path(
    "packages/rag-corpus-registry/src/cap_rag_corpus_registry/registry.py"
)
CATALOG = Path("services/ai-intelligence/contracts/v1/tool-catalog.v1.json")
COPIED = (
    "services/ai-intelligence/src",
    "services/ai-intelligence/contracts",
    "packages/agent-run-store/src",
    "packages/artifacts/src",
    "packages/contracts/src",
    "packages/contracts/registry",
    "packages/rag-corpus-registry/src",
    "packages/service-auth/src",
    "services/manufacturing-core/contracts",
    "services/scheduler-service/contracts",
    "services/manufacturing-simulator/contracts",
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    for relative in COPIED:
        shutil.copytree(ROOT / relative, tmp_path / relative)
    shutil.copy2(ROOT / INVENTORY, tmp_path / INVENTORY)
    return tmp_path


def _append(path: Path, source: str) -> None:
    path.write_text(path.read_text(encoding="utf-8") + source, encoding="utf-8")


def _inventory(root: Path) -> dict[str, Any]:
    return json.loads((root / INVENTORY).read_text(encoding="utf-8"))


def _write_json(path: Path, value: Any) -> None:
    path.write_text(json.dumps(value, indent=2), encoding="utf-8")


def test_current_ai_surface_matches_the_reviewed_inventory() -> None:
    assert check(ROOT) == []
    assert main(["check", str(ROOT)]) == 0


def test_the_copied_fixture_repository_is_clean(repo: Path) -> None:
    assert check(repo) == []


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("import subprocess\n", "shell/process capability import subprocess"),
        ("from subprocess import run\n", "shell/process capability import subprocess"),
        ("import os\nos.system('id')\n", "shell/process call os.system"),
        ("import os\nos.popen('id')\n", "shell/process call os.popen"),
        ("from os import execvp\n", "shell/process capability import os.execvp"),
        (
            "import asyncio\nasyncio.create_subprocess_shell('id')\n",
            "subprocess capability .create_subprocess_shell",
        ),
        ("import pty\n", "shell/process capability import pty"),
        ("import multiprocessing\n", "shell/process capability import multiprocessing"),
        ("import ctypes\n", "dynamic code execution import ctypes"),
        ("eval('1')\n", "dynamic code execution eval()"),
        ("exec('x = 1')\n", "dynamic code execution exec()"),
        ("__import__('os')\n", "dynamic code execution __import__()"),
        (
            "import importlib\nimportlib.import_module('os')\n",
            "dynamic import .import_module",
        ),
        (
            "import psycopg\n",
            "SQL driver import psycopg outside a declared SQL boundary",
        ),
        (
            "import sqlite3\n",
            "SQL driver import sqlite3 outside a declared SQL boundary",
        ),
        (
            "from sqlalchemy import text\n",
            "SQL driver import sqlalchemy outside a declared SQL boundary",
        ),
    ],
)
def test_introducing_shell_sql_or_dynamic_code_in_the_ai_service_fails(
    repo: Path, source: str, expected: str
) -> None:
    _append(repo / SERVICE / "orchestrator.py", source)
    errors = check(repo)
    assert any(expected in error for error in errors), errors


def test_capability_reached_through_a_first_party_dependency_fails(repo: Path) -> None:
    helper = repo / "packages/contracts/src/cap_contracts/helper.py"
    helper.write_text("import subprocess\n", encoding="utf-8")
    _append(repo / SERVICE / "clients.py", "from cap_contracts import helper\n")
    errors = check(repo)
    assert "cap_contracts.helper: shell/process capability import subprocess" in errors


def test_unreached_first_party_shell_code_is_not_part_of_the_surface(
    repo: Path,
) -> None:
    # cap_contracts.ci_gate shells out to git but is never imported by the AI service.
    (repo / "packages/contracts/src/cap_contracts/unused.py").write_text(
        "import subprocess\n", encoding="utf-8"
    )
    assert check(repo) == []


def test_a_new_sql_boundary_must_be_reviewed(repo: Path) -> None:
    store = repo / "packages/artifacts/src/cap_artifacts/store.py"
    _append(store, "import psycopg\n")
    errors = check(repo)
    assert any(
        "cap_artifacts.store: SQL driver import psycopg outside" in e for e in errors
    )
    assert any(e.startswith("SQL boundaries changed") for e in errors)


@pytest.mark.parametrize(
    "method",
    [
        "    def run_sql(self, text):\n        return self.conn.execute(text)\n",
        "    def run_sql(self, table):\n"
        "        return self.conn.execute(f'SELECT * FROM {table}')\n",
        "    def run_sql(self, where):\n"
        "        return self.conn.execute('SELECT 1 WHERE ' + where)\n",
        "    def run_sql(self, text):\n"
        "        return self.conn.cursor().executemany(text, [])\n",
    ],
)
def test_the_sql_boundary_may_not_execute_caller_supplied_sql(
    repo: Path, method: str
) -> None:
    _append(repo / RAG_REGISTRY, method)
    errors = check(repo)
    assert any(
        "cap_rag_corpus_registry.registry:" in e and "non-static SQL text" in e
        for e in errors
    ), errors


def test_only_the_declared_migration_function_may_apply_packaged_sql(
    repo: Path,
) -> None:
    inventory = _inventory(repo)
    inventory["sql_boundaries"]["cap_rag_corpus_registry.registry"][
        "migration_functions"
    ] = []
    _write_json(repo / INVENTORY, inventory)
    errors = check(repo)
    assert any("non-static SQL text" in e for e in errors), errors


def test_the_ai_service_itself_cannot_be_declared_a_sql_boundary(repo: Path) -> None:
    _append(repo / SERVICE / "clients.py", "import psycopg\n")
    inventory = _inventory(repo)
    inventory["sql_boundaries"]["ai_intelligence.clients"] = {"reason": "x"}
    _write_json(repo / INVENTORY, inventory)
    errors = check(repo)
    assert (
        "ai_intelligence.clients: the AI service itself may not be a SQL boundary"
        in errors
    )


def test_a_new_third_party_library_must_be_reviewed(repo: Path) -> None:
    _append(repo / SERVICE / "clients.py", "import requests\n")
    assert any(e.startswith("third_party_modules changed") for e in check(repo))


@pytest.mark.parametrize(
    ("field", "value", "expected"),
    [
        ("shell_capabilities", ["subprocess"], "shell_capabilities must stay empty"),
        ("accepted_exceptions", [{"x": 1}], "accepted_exceptions must stay empty"),
    ],
)
def test_the_inventory_cannot_waive_shell_or_record_silent_exceptions(
    repo: Path, field: str, value: Any, expected: str
) -> None:
    inventory = _inventory(repo)
    inventory[field] = value
    _write_json(repo / INVENTORY, inventory)
    assert any(expected in error for error in check(repo))


def _add_catalog_tool(repo: Path, tool_id: str, authority: str = "READ") -> None:
    catalog = json.loads((repo / CATALOG).read_text(encoding="utf-8"))
    extra = dict(catalog["tools"][0])
    extra.update(tool_id=tool_id, authority=authority)
    catalog["tools"].append(extra)
    _write_json(repo / CATALOG, catalog)


@pytest.mark.parametrize(
    ("tool_id", "authority", "expected"),
    [
        ("core.sql.read", "READ", "tool id names a shell/SQL/execution capability"),
        ("host.shell.run", "READ", "tool id names a shell/SQL/execution capability"),
        ("core.order.execute", "EXECUTE", "is not READ/SIMULATE/PROPOSE"),
    ],
)
def test_a_shell_sql_or_execute_tool_in_the_catalog_fails(
    repo: Path, tool_id: str, authority: str, expected: str
) -> None:
    _add_catalog_tool(repo, tool_id, authority)
    errors = check(repo)
    assert "model tool catalog differs from the reviewed inventory" in errors
    assert any(expected in error for error in errors), errors


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        (
            {"type": "object", "properties": {"x": {"type": "string"}}},
            "tool input object is not closed",
        ),
        (
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"note": {"type": "string"}},
            },
            "tool input string is unconstrained",
        ),
        (
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"sql": {"type": "string", "enum": ["a"]}},
            },
            "names a query/command",
        ),
        (
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"shell_command": {"type": "string", "enum": ["a"]}},
            },
            "names a query/command",
        ),
        (
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"x": {"type": "string", "pattern": "[a-z]+"}},
            },
            "tool input pattern is not anchored",
        ),
        (
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {"x": {"type": "string", "format": "uri"}},
            },
            "is not bounded",
        ),
    ],
)
def test_tool_inputs_must_be_closed_and_constrained(
    schema: dict[str, Any], expected: str
) -> None:
    assert any(expected in error for error in check_input_schema("t", schema))


def test_a_free_text_field_in_a_published_tool_input_fails(repo: Path) -> None:
    registry = json.loads(
        (repo / "packages/contracts/registry/ai.tool-interface.v1.json").read_text(
            encoding="utf-8"
        )
    )
    schema_path = repo / registry["output_schema"]["path"]
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    schema["$defs"]["CoreOrderRead"]["properties"]["input"]["properties"]["query"] = {
        "type": "string"
    }
    _write_json(schema_path, schema)
    errors = check(repo)
    assert any("'query' names a query/command" in e for e in errors), errors
    assert any("string is unconstrained" in e for e in errors), errors


# Dynamic checks against the real runtime registry: the model cannot reach a
# tool, handler or input outside the reviewed surface.


def _registry(
    root: Path = ROOT, handlers: dict[str, Any] | None = None
) -> ToolRegistry:
    return ToolRegistry.load(
        root, handlers=handlers or {}, authorizer=lambda _definition, _context: True
    )


def _invocation() -> dict[str, Any]:
    return json.loads(
        (
            ROOT / "services/ai-intelligence/contracts/v1/ai-tool.core-order-read.json"
        ).read_text(encoding="utf-8")
    )


@pytest.mark.parametrize("tool_id", ["shell.exec", "sql.query", "os.system"])
def test_runtime_dispatch_refuses_shell_and_sql_tools(tool_id: str) -> None:
    invocation = _invocation() | {"tool_id": tool_id}
    context = ToolContext(
        world_id=str(invocation["world_id"]),
        world_kind=WorldKind.PRIMARY,
        task_type="ROOT_CAUSE_ANALYSIS",
        allowed_tool_ids=frozenset({tool_id}),
    )
    with pytest.raises(ToolDispatchError) as error:
        asyncio.run(_registry().dispatch(invocation, context))
    assert error.value.code == "UNKNOWN_TOOL"


def _order_context(invocation: dict[str, Any]) -> ToolContext:
    return ToolContext(
        world_id=str(invocation["world_id"]),
        world_kind=WorldKind.PRIMARY,
        task_type="ROOT_CAUSE_ANALYSIS",
        allowed_tool_ids=frozenset({"core.order.read"}),
    )


@pytest.mark.parametrize(
    "order_id",
    ["O-1; DROP TABLE core.orders", "O-1' OR '1'='1", "id && id", "a\nb", ""],
)
def test_runtime_dispatch_refuses_injection_shaped_arguments(order_id: str) -> None:
    invocation = _invocation()
    invocation["input"]["order_id"] = order_id
    with pytest.raises(ToolDispatchError) as error:
        asyncio.run(_registry().dispatch(invocation, _order_context(invocation)))
    assert error.value.code == "INVALID_TOOL_INVOCATION"


@pytest.mark.parametrize("order_id", ["$(id)", "`id`", "O-1;id"])
def test_schema_valid_metacharacters_reach_the_typed_handler_only_as_data(
    order_id: str,
) -> None:
    seen: list[Any] = []

    async def read_order(call: Any, _context: ToolContext) -> Any:
        seen.append(dict(call.input))
        raise ToolFailure(ToolResultStatus.NO_DATA, "ORDER_NOT_FOUND")

    invocation = _invocation()
    invocation["input"]["order_id"] = order_id
    result = asyncio.run(
        _registry(handlers={"core.order.read": read_order}).dispatch(
            invocation, _order_context(invocation)
        )
    )
    assert seen == [{"order_id": order_id}]
    assert result.status is ToolResultStatus.NO_DATA


def test_runtime_refuses_a_handler_for_an_unregistered_shell_tool() -> None:
    async def run_shell(_call: Any, _context: ToolContext) -> ToolHandlerResult:
        raise AssertionError("must not be registered")  # pragma: no cover

    with pytest.raises(ValueError, match="unregistered tool"):
        ToolRegistry.load(
            ROOT,
            handlers={"shell.exec": cast(Any, run_shell)},
            authorizer=lambda _definition, _context: True,
        )


def test_runtime_refuses_a_catalog_that_grows_a_sql_tool(repo: Path) -> None:
    _add_catalog_tool(repo, "core.sql.read")
    with pytest.raises(ValueError, match="mismatch|differ|unexpected"):
        _registry(repo)
