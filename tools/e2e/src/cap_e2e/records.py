"""Load a run directory and refuse it unless its bytes are intact and complete.

The hashes here detect accidental or naive change of a run directory. They cannot
prove that history was not rewritten: whoever can edit the directory can recompute
them or delete a sidecar. Invalidation that must bind formal acceptance therefore
needs a ``DispositionStore`` outside the run directory; none is bound yet.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, Protocol

from cap_e2e.common import (
    HarnessError,
    own_schema,
    read_json,
    schema_errors,
    sha256,
)
from cap_e2e.runner import Stage, steps_for

INTERVENTIONS = "interventions.log"


class DispositionStore(Protocol):
    """Where invalidations of a run are kept, outside the run directory.

    A real store must be append-only and deletion-resistant under a trust boundary the
    run's author cannot cross (for example the platform's evidence storage). Only a
    registered store is trusted; nothing here can establish that by itself.
    """

    @property
    def store_id(self) -> str: ...

    def interventions(self, run_id: str, record_sha256: str) -> tuple[str, ...] | None:
        """The recorded invalidations of exactly this record; ``None`` if unreadable."""
        ...


REAL_DISPOSITION_STORES: Mapping[str, Callable[[], DispositionStore]] = {}
"""Trusted stores. Empty: with none, formal acceptance is unavailable."""


def note_intervention(run: Path, reason: str) -> None:
    """Append an ADVISORY note to the run's local sidecar.

    The sidecar sits next to the record it judges and can be deleted, so it can only
    add a refusal, never remove one; it does not replace a ``DispositionStore``."""
    if not reason.strip() or "\n" in reason:
        raise HarnessError("an intervention needs a one-line reason")
    load_record(run)
    with (run / INTERVENTIONS).open("a", encoding="utf-8") as stream:
        stream.write(reason.strip() + "\n")


def load_record(run: Path) -> dict[str, Any]:
    """The record of ``run``; raises on tampering, missing or extra output."""
    path = run / "record.json"
    record = read_json(path)
    errors = schema_errors(own_schema("run-record.schema.json"), record)
    if errors:
        raise HarnessError(f"record: {'; '.join(errors[:5])}")
    try:
        declared = (run / "record.sha256").read_text("utf-8").strip()
    except OSError:
        raise HarnessError("record.sha256 is missing") from None
    if sha256(path.read_bytes()) != declared:
        raise HarnessError("record.json does not match record.sha256")
    names = [entry["step"] for entry in record["steps"]]
    if names != list(steps_for(Stage(record["stage"]))):
        raise HarnessError("the record does not hold exactly the stage's steps")
    listed: set[str] = set()
    for entry in record["steps"]:
        name = entry["raw_file"]
        if name is None:
            if entry["status"] == "PASS" or entry["data"]:
                raise HarnessError(f"{entry['step']}: observation without raw output")
            continue
        listed.add(name)
        try:
            payload = (run / "raw" / name).read_bytes()
        except OSError:
            raise HarnessError(f"{entry['step']}: raw output is missing") from None
        if sha256(payload) != entry["raw_sha256"]:
            raise HarnessError(f"{entry['step']}: raw output was changed")
        if json.loads(payload) != entry["data"]:
            raise HarnessError(f"{entry['step']}: record data differs from raw output")
    present = {item.name for item in (run / "raw").iterdir()}
    if present != listed:
        raise HarnessError("raw output holds unlisted files")
    noted = run / INTERVENTIONS  # advisory, deletable: see the module note
    if noted.exists():
        record["manual_interventions"] += noted.read_text("utf-8").splitlines()
    return record
