#!/usr/bin/env python3
"""RecoveryDependencyGraph check (WP-DR-003, FR-PLAT-009, DR-INV-04, DR-INV-08).

``infra/recovery/recovery_graph.json`` classifies every persistent store of the
platform. This check keeps it complete and sound against the composition itself:

* every top-level Compose volume, every database the composition creates and
  every artifact/MLflow bucket appears exactly once;
* RC-A/RC-B stores name an existing backup implementation;
* RC-C stores name an existing rebuild procedure whose sources are all RC-A or
  RC-B stores of the graph: a derived store is never rebuilt from another
  derived store, and nothing is rebuilt from a store the graph does not know;
* RC-D stores state why their loss is accepted; MIXED stores list the
  classified stores that cover them.

Exit 0 when sound, 1 on a violation, 2 when an input cannot be read.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, cast

import yaml

REPO = Path(__file__).resolve().parents[2]
GRAPH = REPO / "infra/recovery/recovery_graph.json"
COMPOSE = REPO / "infra/compose/compose.yaml"
CONVENTIONS = REPO / "packages/artifacts/src/cap_artifacts/conventions.py"
CLASSES = {"RC-A", "RC-B", "RC-C", "RC-D", "MIXED"}
DB_TUPLE = re.compile(r"\('([a-z_]+)',\s*'cap_[a-z_]+'\)")


class Unreadable(Exception):
    pass


def composition_inventory(compose_text: str, conventions_text: str) -> set[str]:
    """Store identities the running composition actually has."""
    try:
        compose = cast(dict[str, Any], yaml.safe_load(compose_text))
    except yaml.YAMLError as exc:
        raise Unreadable(f"compose.yaml: {exc}") from exc
    found = {f"volume:{name}" for name in (compose.get("volumes") or {})}
    services = cast(dict[str, Any], compose.get("services") or {})
    postgres = cast(dict[str, Any], services.get("postgres") or {})
    env = cast(dict[str, Any], postgres.get("environment") or {})
    if env.get("POSTGRES_DB"):
        found.add(f"postgres:{env['POSTGRES_DB']}")
    created = re.search(r"CREATE DATABASE.*?\\gexec", compose_text, re.DOTALL)
    if created is None:
        raise Unreadable("compose.yaml: no CREATE DATABASE block")
    found |= {f"postgres:{name}" for name in DB_TUPLE.findall(created.group(0))}
    found |= {
        f"bucket:{b}"
        for b in re.findall(r'"(cap-artifacts-rc-[bcd])"', conventions_text)
    }
    found |= {f"bucket:{b}" for b in re.findall(r"s3://([a-z0-9-]+)", compose_text)}
    if not any(s.startswith("postgres:") for s in found) or not any(
        s.startswith("volume:") for s in found
    ):
        raise Unreadable("composition inventory is empty")
    return found


def graph_problems(graph: dict[str, Any], inventory: set[str], repo: Path) -> list[str]:
    problems: list[str] = []
    if graph.get("schema") != "cap.recovery-dependency-graph/v1":
        problems.append("graph schema is not cap.recovery-dependency-graph/v1")
    raw = graph.get("stores")
    stores = [
        cast(dict[str, Any], s)
        for s in cast(list[object], raw or [])
        if isinstance(s, dict)
    ]
    ids = [str(s.get("id")) for s in stores]
    by_id = {str(s.get("id")): s for s in stores}
    for duplicate in sorted({i for i in ids if ids.count(i) > 1}):
        problems.append(f"{duplicate}: classified more than once")
    for missing in sorted(inventory - set(ids)):
        problems.append(
            f"{missing}: persistent store of the composition is not classified"
        )

    def ref_exists(store: str, ref: object) -> None:
        for part in str(ref or "").split(";"):
            part = part.strip()
            if not part or not (repo / part).exists():
                problems.append(f"{store}: referenced path {part!r} does not exist")

    for store in stores:
        sid = str(store.get("id"))
        cls = store.get("class")
        if cls not in CLASSES:
            problems.append(f"{sid}: class {cls!r} is not one of {sorted(CLASSES)}")
            continue
        if cls in {"RC-A", "RC-B"}:
            backup = cast(dict[str, Any], store.get("backup") or {})
            if not backup:
                problems.append(f"{sid}: {cls} store has no backup (DR-INV-03)")
            else:
                ref_exists(sid, backup.get("ref"))
        elif cls == "RC-C":
            rebuild = cast(dict[str, Any], store.get("rebuild") or {})
            if not rebuild:
                problems.append(f"{sid}: RC-C store has no rebuild path (DR-INV-04)")
                continue
            ref_exists(sid, rebuild.get("ref"))
            sources = cast(list[object], rebuild.get("sources") or [])
            if not sources:
                problems.append(f"{sid}: RC-C rebuild names no canonical source")
            for source in sources:
                origin = by_id.get(str(source))
                if origin is None:
                    problems.append(
                        f"{sid}: rebuild source {source} is not in the graph"
                    )
                elif origin.get("class") not in {"RC-A", "RC-B"}:
                    problems.append(
                        f"{sid}: rebuild source {source} is {origin.get('class')}; "
                        "derived state is rebuilt only from canonical RC-A/RC-B sources"
                    )
        elif cls == "RC-D":
            if not str(store.get("loss_accepted") or "").strip():
                problems.append(
                    f"{sid}: RC-D store does not state why loss is accepted"
                )
        else:  # MIXED
            covered = cast(list[object], store.get("covered_by") or [])
            if not covered:
                problems.append(f"{sid}: MIXED store lists no covering stores")
            for part in covered:
                if str(part) not in by_id:
                    problems.append(f"{sid}: covering store {part} is not in the graph")
    return problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="RecoveryDependencyGraph check (WP-DR-003)"
    )
    parser.add_argument("--graph", type=Path, default=GRAPH)
    parser.add_argument("--compose", type=Path, default=COMPOSE)
    args = parser.parse_args(argv)
    try:
        graph = json.loads(args.graph.read_text("utf-8"))
        inventory = composition_inventory(
            args.compose.read_text("utf-8"), CONVENTIONS.read_text("utf-8")
        )
    except (OSError, json.JSONDecodeError, Unreadable) as exc:
        print(f"recovery graph UNREADABLE: {exc}", file=sys.stderr)
        return 2
    problems = graph_problems(cast(dict[str, Any], graph), inventory, REPO)
    for problem in problems:
        print(f"VIOLATION: {problem}", file=sys.stderr)
    stores = cast(list[dict[str, Any]], graph.get("stores", []))
    counts = {c: sum(1 for s in stores if s.get("class") == c) for c in sorted(CLASSES)}
    print(
        f"recovery graph: {len(stores)} stores {counts}; "
        f"{len(inventory)} composition stores covered: {'PASS' if not problems else 'FAIL'}"
    )
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
