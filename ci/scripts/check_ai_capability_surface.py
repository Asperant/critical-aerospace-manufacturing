#!/usr/bin/env python3
"""WP-SEC-004: keep shell and arbitrary SQL out of reach of the AI layer.

FR-SEC-004 / FR-SEC-005. Two surfaces are checked against the reviewed
inventory in ``services/ai-intelligence/capability_surface.v1.json``:

* the model-facing surface: the tool catalog the AI layer can invoke, its
  authority tags and the closed, constrained input schemas of each tool;
* the in-process surface: every module the AI service can import (its own
  package plus the first-party modules reached transitively), scanned with
  ``ast`` for shell/process execution, dynamic code execution and SQL drivers.

SQL drivers are only allowed in the inventory's declared persistence
boundaries, and there every ``execute`` must receive static SQL text; the
only exemption is the declared migration function, which applies packaged
migration files and is never run with the AI service's runtime identity.
Anything not in the inventory fails the check, so introducing a new
capability requires an explicit, reviewed inventory change.
"""

from __future__ import annotations

import ast
import json
import re
import sys
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

ROOT = Path(__file__).resolve().parents[2]
INVENTORY = Path("services/ai-intelligence/capability_surface.v1.json")
SCHEMA_VERSION = "cap-ai-capability-surface-v1"

SHELL_MODULES = frozenset(
    {
        "_posixsubprocess",
        "subprocess",
        "pty",
        "multiprocessing",
        "concurrent.futures.process",
        "pexpect",
        "sh",
        "plumbum",
        "paramiko",
        "fabric",
        "invoke",
        "docker",
    }
)
OS_PROCESS_ATTRS = re.compile(
    r"(system|popen|exec[lv]p?e?|spawn[lv]p?e?|posix_spawnp?|fork|forkpty|startfile)\Z"
)
PROCESS_METHODS = frozenset(
    {
        "create_subprocess_exec",
        "create_subprocess_shell",
        "subprocess_exec",
        "subprocess_shell",
    }
)
DYNAMIC_MODULES = frozenset(
    {"runpy", "code", "codeop", "ctypes", "cffi", "pickle", "marshal", "shelve"}
)
DYNAMIC_BUILTINS = frozenset({"eval", "exec", "compile", "__import__"})
SQL_MODULES = frozenset(
    {
        "psycopg",
        "psycopg2",
        "psycopg_pool",
        "asyncpg",
        "sqlalchemy",
        "sqlmodel",
        "sqlite3",
        "aiosqlite",
        "pymysql",
        "MySQLdb",
        "duckdb",
        "pyodbc",
        "oracledb",
        "cx_Oracle",
        "peewee",
        "databases",
    }
)
SQL_EXECUTE_METHODS = frozenset({"execute", "executemany"})
ALLOWED_AUTHORITIES = frozenset({"READ", "SIMULATE", "PROPOSE"})
FORBIDDEN_TOOL_TOKENS = frozenset(
    {
        "bash",
        "cmd",
        "command",
        "eval",
        "exec",
        "execute",
        "raw",
        "script",
        "sh",
        "shell",
        "sql",
        "subprocess",
    }
)
FORBIDDEN_INPUT_NAMES = frozenset(
    {
        "cmd",
        "code",
        "command",
        "expression",
        "query",
        "script",
        "shell",
        "sql",
        "statement",
    }
)
CONSTRAINED_STRING_KEYS = ("enum", "const", "pattern", "format")
SAFE_STRING_FORMATS = frozenset({"uuid", "date-time", "date"})


@dataclass(frozen=True)
class Module:
    name: str
    path: Path
    is_package: bool


def first_party_modules(root: Path) -> dict[str, Module]:
    """Every importable module under the repository's ``*/*/src`` trees."""
    modules: dict[str, Module] = {}
    for src in sorted(root.glob("*/*/src")):
        for path in sorted(src.rglob("*.py")):
            parts = list(path.relative_to(src).with_suffix("").parts)
            is_package = parts[-1] == "__init__"
            if is_package:
                parts = parts[:-1]
            if not parts:
                continue
            modules[".".join(parts)] = Module(".".join(parts), path, is_package)
    return modules


def _imports(module: Module, tree: ast.AST) -> Iterator[str]:
    package = module.name if module.is_package else module.name.rpartition(".")[0]
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = package.split(".")
                if node.level > 1:
                    base_parts = base_parts[: -(node.level - 1)]
                base = ".".join(base_parts)
                target = f"{base}.{node.module}" if node.module else base
            else:
                target = node.module or ""
            yield target
            for alias in node.names:
                yield f"{target}.{alias.name}"


def _parents(name: str) -> Iterator[str]:
    parts = name.split(".")
    for index in range(1, len(parts) + 1):
        yield ".".join(parts[:index])


def import_closure(
    root: Path, entry_package: str
) -> tuple[dict[str, Module], dict[str, set[str]], dict[str, ast.Module]]:
    """First-party modules reachable from ``entry_package`` and their external imports."""
    known = first_party_modules(root)
    queue = sorted(
        name
        for name in known
        if name == entry_package or name.startswith(entry_package + ".")
    )
    if not queue:
        raise ValueError(f"entry package {entry_package} not found")
    reached: dict[str, Module] = {}
    external: dict[str, set[str]] = {}
    trees: dict[str, ast.Module] = {}
    while queue:
        name = queue.pop()
        if name in reached:
            continue
        module = known[name]
        reached[name] = module
        tree = ast.parse(module.path.read_text(encoding="utf-8"), str(module.path))
        trees[name] = tree
        for target in _imports(module, tree):
            local = [parent for parent in _parents(target) if parent in known]
            if local:
                queue.extend(parent for parent in local if parent not in reached)
            elif target:
                external.setdefault(name, set()).add(target)
        queue.extend(p for p in _parents(name) if p in known and p not in reached)
    return reached, external, trees


def _is_static_sql(node: ast.expr) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _is_static_sql(node.left) and _is_static_sql(node.right)
    if isinstance(node, ast.Name):
        return node.id.isupper()
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        func = node.func
        # sql.SQL("...") with static text, optionally .format(Identifier(...), ...)
        if func.attr == "SQL" and len(node.args) == 1:
            return _is_static_sql(node.args[0])
        if func.attr == "format":
            return _is_static_sql(func.value)
    return False


def _enclosing_functions(tree: ast.AST) -> dict[int, str]:
    owners: dict[int, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            for child in ast.walk(node):
                owners.setdefault(id(child), node.name)
    return owners


def scan_module(
    name: str,
    tree: ast.Module,
    external: Iterable[str],
    *,
    sql_boundary: bool,
    migration_functions: frozenset[str],
) -> list[str]:
    errors: list[str] = []
    seen: set[str] = set()
    for target in sorted(set(external)):
        parents = set(_parents(target))
        found: list[str] = []
        for hit in sorted(parents & SHELL_MODULES):
            found.append(f"{name}: shell/process capability import {hit}")
        for hit in sorted(parents & DYNAMIC_MODULES):
            found.append(f"{name}: dynamic code execution import {hit}")
        if not sql_boundary:
            for hit in sorted(parents & SQL_MODULES):
                found.append(
                    f"{name}: SQL driver import {hit} outside a declared SQL boundary"
                )
        if target == "importlib.import_module":
            found.append(f"{name}: dynamic import capability {target}")
        if target.startswith("os.") and OS_PROCESS_ATTRS.match(target[3:]):
            found.append(f"{name}: shell/process capability import {target}")
        for message in found:
            if message not in seen:
                seen.add(message)
                errors.append(message)

    owners = _enclosing_functions(tree)
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, ast.Attribute):
            if (
                isinstance(node.value, ast.Name)
                and node.value.id == "os"
                and OS_PROCESS_ATTRS.match(node.attr)
            ):
                errors.append(f"{name}:{line}: shell/process call os.{node.attr}")
            if node.attr in PROCESS_METHODS:
                errors.append(f"{name}:{line}: subprocess capability .{node.attr}")
            if node.attr == "import_module":
                errors.append(f"{name}:{line}: dynamic import .import_module")
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in DYNAMIC_BUILTINS
        ):
            errors.append(f"{name}:{line}: dynamic code execution {node.func.id}()")
        if (
            sql_boundary
            and isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in SQL_EXECUTE_METHODS
            and owners.get(id(node)) not in migration_functions
            and (not node.args or not _is_static_sql(node.args[0]))
        ):
            errors.append(f"{name}:{line}: SQL boundary executes non-static SQL text")
    return errors


def _walk_schema(node: object, path: str) -> Iterator[tuple[str, dict[str, Any]]]:
    if isinstance(node, dict):
        mapping = cast(dict[str, Any], node)
        yield path, mapping
        for key, value in mapping.items():
            yield from _walk_schema(value, f"{path}/{key}")
    elif isinstance(node, list):
        for index, value in enumerate(cast(list[Any], node)):
            yield from _walk_schema(value, f"{path}[{index}]")


def _tokens(value: str) -> set[str]:
    return {token for token in re.split(r"[^a-z0-9]+", value.lower()) if token}


def check_input_schema(tool_id: str, schema: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for path, node in _walk_schema(schema, tool_id):
        types: object = node.get("type")
        type_set: set[object] = (
            set(cast(list[object], types)) if isinstance(types, list) else {types}
        )
        if "object" in type_set or "properties" in node:
            if node.get("additionalProperties") is not False:
                errors.append(f"{path}: tool input object is not closed")
            for prop in node.get("properties", {}):
                if _tokens(prop) & FORBIDDEN_INPUT_NAMES:
                    errors.append(
                        f"{path}: tool input field {prop!r} names a query/command"
                    )
        if "string" in type_set:
            kinds = [key for key in CONSTRAINED_STRING_KEYS if key in node]
            if not kinds:
                errors.append(f"{path}: tool input string is unconstrained")
            pattern = node.get("pattern")
            if pattern is not None and not (
                pattern.startswith("^") and pattern.endswith("$")
            ):
                errors.append(f"{path}: tool input pattern is not anchored")
            fmt = node.get("format")
            if kinds == ["format"] and fmt not in SAFE_STRING_FORMATS:
                errors.append(f"{path}: tool input format {fmt!r} is not bounded")
    return errors


def check_model_surface(root: Path, inventory: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    catalog_path = root / "services/ai-intelligence/contracts/v1/tool-catalog.v1.json"
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    tools = {
        str(tool["tool_id"]): {
            "authority": tool["authority"],
            "side_effect": tool["side_effect"],
            "input_schema_name": tool["input_schema_name"],
        }
        for tool in catalog.get("tools", [])
    }
    declared = inventory.get("model_tools", {})
    if {
        k: {"authority": v["authority"], "side_effect": v["side_effect"]}
        for k, v in tools.items()
    } != declared:
        errors.append("model tool catalog differs from the reviewed inventory")
    registry = json.loads(
        (root / "packages/contracts/registry/ai.tool-interface.v1.json").read_text(
            encoding="utf-8"
        )
    )
    schema = json.loads(
        (root / registry["output_schema"]["path"]).read_text(encoding="utf-8")
    )
    for tool_id, tool in sorted(tools.items()):
        if tool["authority"] not in ALLOWED_AUTHORITIES:
            errors.append(
                f"{tool_id}: authority {tool['authority']} is not READ/SIMULATE/PROPOSE"
            )
        if _tokens(tool_id) & FORBIDDEN_TOOL_TOKENS:
            errors.append(f"{tool_id}: tool id names a shell/SQL/execution capability")
        definition = schema.get("$defs", {}).get(tool["input_schema_name"])
        if not isinstance(definition, dict):
            errors.append(
                f"{tool_id}: input schema {tool['input_schema_name']} missing"
            )
            continue
        errors.extend(check_input_schema(tool_id, cast(dict[str, Any], definition)))
    return errors


def computed_surface(
    root: Path, inventory: dict[str, Any]
) -> tuple[dict[str, Any], list[str]]:
    entry = inventory["entry_package"]
    boundaries = inventory.get("sql_boundaries", {})
    reached, external, trees = import_closure(root, entry)
    errors: list[str] = []
    for name in sorted(reached):
        boundary = boundaries.get(name)
        if boundary is not None and name.startswith(entry):
            errors.append(f"{name}: the AI service itself may not be a SQL boundary")
            boundary = None
        migrations: frozenset[str] = (
            frozenset(str(item) for item in boundary.get("migration_functions", []))
            if boundary
            else frozenset()
        )
        errors.extend(
            scan_module(
                name,
                trees[name],
                external.get(name, set()),
                sql_boundary=boundary is not None,
                migration_functions=migrations,
            )
        )
    stdlib = set(sys.stdlib_module_names)
    third_party = sorted(
        {
            target.split(".")[0]
            for targets in external.values()
            for target in targets
            if target.split(".")[0] not in stdlib
            and target.split(".")[0] != "__future__"
        }
    )
    sql_reached = sorted(
        name
        for name, targets in external.items()
        if any(set(_parents(t)) & SQL_MODULES for t in targets)
    )
    surface = {
        "first_party_packages": sorted({name.split(".")[0] for name in reached}),
        "third_party_modules": third_party,
        "sql_boundaries": sql_reached,
    }
    return surface, errors


def check(root: Path = ROOT) -> list[str]:
    inventory = json.loads((root / INVENTORY).read_text(encoding="utf-8"))
    if inventory.get("schema_version") != SCHEMA_VERSION:
        return [f"{INVENTORY}: unsupported schema_version"]
    errors = check_model_surface(root, inventory)
    surface, scan_errors = computed_surface(root, inventory)
    errors.extend(scan_errors)
    for key in ("first_party_packages", "third_party_modules"):
        if surface[key] != sorted(inventory.get(key, [])):
            errors.append(
                f"{key} changed: reviewed {sorted(inventory.get(key, []))}, "
                f"reachable {surface[key]}"
            )
    if surface["sql_boundaries"] != sorted(inventory.get("sql_boundaries", {})):
        errors.append(
            f"SQL boundaries changed: reviewed {sorted(inventory.get('sql_boundaries', {}))}, "
            f"reachable {surface['sql_boundaries']}"
        )
    if inventory.get("shell_capabilities") != []:
        errors.append("shell_capabilities must stay empty (FR-SEC-004, X-289)")
    if inventory.get("accepted_exceptions") != []:
        errors.append("accepted_exceptions must stay empty unless change-controlled")
    return errors


def main(argv: list[str]) -> int:
    root = Path(argv[1]).resolve() if len(argv) > 1 else ROOT
    errors = check(root)
    for error in errors:
        print(f"AI capability surface: {error}", file=sys.stderr)
    if not errors:
        print("AI capability surface: no shell/arbitrary-SQL capability reachable")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
