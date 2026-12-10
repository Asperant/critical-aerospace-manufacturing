"""Command line: preflight, run, verify, compare.

Exit codes: 0 PASS, 1 FAIL, 3 NOT_EXECUTED or UNAVAILABLE, 2 unusable input.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from cap_release.manifest import fingerprint

from cap_e2e.common import HarnessError, Status, sha256
from cap_e2e.gates import compare, evaluate, formal_refusals, verdict
from cap_e2e.preflight import (
    checkout_identity,
    load_bindings,
    overall,
    run_preflight,
)
from cap_e2e.records import (
    REAL_DISPOSITION_STORES,
    DispositionStore,
    load_record,
    note_intervention,
)
from cap_e2e.runner import REAL_DRIVERS, RunIdentity, Stage, run_stage
from cap_e2e.scenario import load_checkpoint, load_evaluator, load_scenario

EXIT = {
    Status.PASS: 0,
    Status.FAIL: 1,
    Status.UNAVAILABLE: 3,
    Status.NOT_EXECUTED: 3,
}


def _emit(value: dict[str, Any]) -> None:
    print(json.dumps(value, indent=2, ensure_ascii=False))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cap_e2e", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "run"):
        sub = commands.add_parser(name)
        sub.add_argument("--bindings", type=Path, required=True)
        sub.add_argument("--checkout", type=Path, required=True)
        sub.add_argument("--main-ref", default="origin/main")
        if name == "run":
            sub.add_argument("--stage", choices=[s.value for s in Stage], required=True)
            sub.add_argument("--out", type=Path, required=True)
            sub.add_argument("--world-id")
            sub.add_argument("--driver", choices=sorted(REAL_DRIVERS) or ["none"])
            sub.add_argument("--manual-intervention", action="append", default=[])
    note = commands.add_parser("invalidate")
    note.add_argument("--run", type=Path, required=True)
    note.add_argument("--reason", required=True)
    verify = commands.add_parser("verify")
    verify.add_argument("--run", type=Path, required=True)
    verify.add_argument("--checkout", type=Path, required=True)
    verify.add_argument(
        "--disposition-store", choices=sorted(REAL_DISPOSITION_STORES) or ["none"]
    )
    both = commands.add_parser("compare")
    both.add_argument("--run-a", type=Path, required=True)
    both.add_argument("--run-b", type=Path, required=True)
    both.add_argument("--checkout", type=Path, required=True)
    both.add_argument(
        "--disposition-store", choices=sorted(REAL_DISPOSITION_STORES) or ["none"]
    )
    return parser


def _store(name: str | None) -> DispositionStore | None:
    if name is None or name not in REAL_DISPOSITION_STORES:
        return None
    return REAL_DISPOSITION_STORES[name]()


def _digest(run: Path) -> str:
    return sha256((run / "record.json").read_bytes())


def _preflight_or_run(args: argparse.Namespace) -> int:
    scenario = load_scenario()
    bindings = load_bindings(args.bindings)
    findings, manifest = run_preflight(
        scenario,
        bindings,
        args.checkout,
        main_ref=args.main_ref,
        spec=load_checkpoint(scenario),
    )
    if args.command == "preflight":
        status = overall(findings)
        _emit(
            {
                "result": status.value,
                "scenario": scenario.identity(),
                "findings": [item.to_dict() for item in findings],
            }
        )
        return EXIT[status]
    driver = REAL_DRIVERS[args.driver]() if args.driver in REAL_DRIVERS else None
    release = None
    if manifest is not None:
        release = {
            "release_id": manifest["release_id"],
            "commit": manifest["source"]["commit"],
            "manifest_sha256": fingerprint(manifest),
        }
    environment = bindings["environment_manifest"]
    # The code that runs is this package's checkout, not the one under test.
    commit, clean = checkout_identity(Path(__file__).resolve().parent)
    identity = RunIdentity(
        release=release,
        environment_id=bindings["environment_id"],
        environment_manifest_sha256=sha256(Path(environment).read_bytes())
        if environment
        else None,
        service_versions=[
            {"name": i["name"], "digest": i["digest"]}
            for i in manifest["service_images"]
        ]
        if manifest
        else None,
        contract_catalog=manifest["contract_catalog_version"] if manifest else None,
        bindings_sha256=sha256(args.bindings.read_bytes()),
        checkpoint_spec=load_checkpoint(scenario).identity(),
        runner_commit=commit,
        runner_tree_clean=clean,
    )
    record = run_stage(
        Stage(args.stage),
        scenario,
        findings,
        args.out,
        driver=driver,
        world_id=args.world_id,
        identity=identity,
        stage_timeout_s=bindings["stage_timeout_s"],
        approval_timeout_s=bindings["approval_timeout_s"],
        manual_interventions=tuple(args.manual_intervention),
    )
    status = Status(record["disposition"])
    _emit(
        {
            "result": status.value,
            "run_id": record["run_id"],
            "out": str(args.out),
            "driver": record["driver_id"],
            "gaps": [i for i in record["preflight"] if i["status"] != "PASS"],
        }
    )
    return EXIT[status]


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stderr)
    try:
        if args.command in {"preflight", "run"}:
            return _preflight_or_run(args)
        if args.command == "invalidate":
            note_intervention(args.run, args.reason)
            _emit(
                {
                    "result": "NOTED",
                    "run": str(args.run),
                    "note": "advisory sidecar only: it can be deleted and does not "
                    "bind formal acceptance (that needs a disposition store)",
                }
            )
            return 0
        scenario = load_scenario()
        expected = load_evaluator(scenario)
        head = checkout_identity(args.checkout)[0]
        if args.command == "compare":
            first, second = load_record(args.run_a), load_record(args.run_b)
            gate = compare(first, second)
            store = _store(args.disposition_store)
            spec = load_checkpoint(scenario)
            refused = formal_refusals(
                first, head, store, _digest(args.run_a), spec
            ) + formal_refusals(second, head, store, _digest(args.run_b), spec)
            # Equal outcomes do not help if either run fails its own gates.
            each = [
                verdict(evaluate(item, scenario, expected, args.checkout))
                for item in (first, second)
            ]
            status = gate.status
            if status is Status.PASS and Status.FAIL in each:
                status = Status.FAIL
            elif status is Status.PASS and (refused or set(each) != {Status.PASS}):
                status = Status.NOT_EXECUTED
            _emit(
                {
                    "result": status.value,
                    "comparison": gate.status.value,
                    "run_verdicts": [item.value for item in each],
                    "detail": gate.detail,
                    "formal_refusals": sorted(set(refused)),
                }
            )
            return EXIT[status]
        record = load_record(args.run)
        gates = evaluate(record, scenario, expected, args.checkout)
        checked = verdict(gates)
        store = _store(args.disposition_store)
        refused = formal_refusals(
            record, head, store, _digest(args.run), load_checkpoint(scenario)
        )
        status = checked
        if status is Status.PASS and refused:
            status = Status.NOT_EXECUTED
        evaluation = {
            "run_id": record["run_id"],
            "record_sha256": sha256((args.run / "record.json").read_bytes()),
            "manual_interventions": record["manual_interventions"],
            "disposition_store": store.store_id if store else None,
            "checkout_commit": head,
            "result": status.value,
            "formal_accepted": status is Status.PASS,
            "gate_verdict": checked.value,
            "formal_refusals": refused,
            "gates": [
                {"gate": g.name, "status": g.status.value, "detail": g.detail}
                for g in gates
            ],
        }
        # Each verification is kept with the run under a new number, with the inputs
        # it judged, so an older result cannot be read as the current one.
        number = len(list(args.run.glob("evaluation-*.json"))) + 1
        with (args.run / f"evaluation-{number:03d}.json").open(
            "x", encoding="utf-8"
        ) as stream:
            stream.write(json.dumps(evaluation, indent=2) + "\n")
        _emit(evaluation)
        return EXIT[status]
    except (HarnessError, FileExistsError, FileNotFoundError) as error:
        _emit({"result": "UNUSABLE_INPUT", "detail": str(error)})
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
