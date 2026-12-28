"""Train an Ultralytics YOLO model on a prepared split (WP-VIS-002).

Runs in the separate training environment. Ultralytics is AGPL-3.0 (accepted for
this project); its licence is recorded in every ModelPackage built from these runs.
Training reads only ``train``/``val`` (TRAIN/CALIBRATION) produced by prepare.py;
the FINAL_TEST copy lives in ``final_eval`` and is never passed here.

Writes ``train-record.json`` next to the run: recipe, seed, prepare manifest hash,
pretrained weight hash, package versions and the best-weight hash.

WP-VDATA-004: ``--track`` records the run in MLflow (``training/tracking.py``) and
writes its run id into ``train-record.json``. ``--weights``, ``--seed`` and ``--name``
override the recipe for seed/size campaigns; the defaults reproduce the 1.0.0 runs.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path

import torch
import ultralytics
from ultralytics import YOLO, settings

RECIPES = {
    "ksdd2-detect": {"weights": "yolo11n.pt", "imgsz": 640, "epochs": 120, "batch": 16},
    "ksdd2-segment": {
        "weights": "yolo11n-seg.pt",
        "imgsz": 640,
        "epochs": 120,
        "batch": 16,
    },
    "sv-detect": {"weights": "yolo11n.pt", "imgsz": 256, "epochs": 120, "batch": 32},
    "ksdd2-classify": {
        "weights": "yolo11n-cls.pt",
        "imgsz": 320,
        "epochs": 60,
        "batch": 32,
    },
}
SEED = 20261207


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=sorted(RECIPES))
    parser.add_argument("prepared", type=Path, help="output directory of prepare.py")
    parser.add_argument("runs", type=Path)
    parser.add_argument("--weights", help="pretrained weights; default from recipe")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--name", help="run directory name; default: task")
    parser.add_argument("--track", action="store_true", help="record in MLflow")
    parser.add_argument("--imgsz", type=int, help="override the recipe resolution")
    parser.add_argument("--batch", type=int, help="override the recipe batch size")
    parser.add_argument(
        "--campaign",
        help="campaign id (CHG-105): MLflow experiment vision/<campaign>/<task>",
    )
    parser.add_argument("--row", help="campaign matrix row id, recorded as a tag")
    args = parser.parse_args()
    recipe = dict(RECIPES[args.task])
    if args.weights:
        recipe["weights"] = args.weights
    if args.imgsz:
        recipe["imgsz"] = args.imgsz
    if args.batch:
        recipe["batch"] = args.batch
    seed: int = args.seed
    name: str = args.name or args.task
    prepared: Path = args.prepared
    prepare = json.loads((prepared / "prepare.json").read_text())
    # Our own MLflow record replaces the Ultralytics callback, so the run id,
    # params and tags are exactly the ones the ModelPackage lineage references.
    settings.update({"mlflow": False})
    if not args.track:
        record = _train(args, recipe, seed, name, prepared, prepare, None)
        print(json.dumps(record, indent=1))
        return
    from tracking import log_epochs, log_run_dir, training_run

    params = {
        **recipe,
        "patience": 30,
        "seed": seed,
        "deterministic": True,
        "pretrained_sha256": sha256(Path(recipe["weights"])),
        "dataset_version": prepare.get("dataset_version"),
        "split_manifest": prepare.get("split"),
        "final_test_digest": prepare.get("final_test_digest"),
        "prepare_manifest_sha256": sha256(prepared / "prepare.json"),
    }
    tags = {"data_lane": "SYNTHETIC" if args.task.startswith("sv-") else "PUBLIC"}
    experiment = f"{args.campaign}/{args.task}" if args.campaign else args.task
    if args.campaign:
        tags.update(work_package="WP-VDATA-005", campaign=args.campaign)
    if args.row:
        tags["matrix_row"] = args.row
    with training_run(experiment, name, params, tags) as run_id:
        record = _train(args, recipe, seed, name, prepared, prepare, run_id)
        save_dir = Path(record["run_dir"])
        log_epochs(save_dir / "results.csv")
        log_run_dir(save_dir)
    print(json.dumps(record, indent=1))


def _train(
    args: argparse.Namespace,
    recipe: dict[str, object],
    seed: int,
    name: str,
    prepared: Path,
    prepare: dict[str, object],
    run_id: str | None,
) -> dict[str, object]:
    if args.task == "ksdd2-classify":
        data = str(prepared / "data")
    else:
        data = str(prepared / "data.yaml")
    model = YOLO(str(recipe["weights"]))
    result = model.train(
        data=data,
        imgsz=recipe["imgsz"],
        epochs=recipe["epochs"],
        batch=recipe["batch"],
        patience=30,
        seed=seed,
        deterministic=True,
        workers=4,
        project=str(args.runs),
        name=name,
        exist_ok=False,
        plots=True,
        verbose=False,
    )
    save_dir = (
        Path(result.save_dir) if result is not None else Path(model.trainer.save_dir)
    )
    best = save_dir / "weights" / "best.pt"
    record = {
        "schema": "vision.training-record/v1",
        "task": args.task,
        "recipe": {**recipe, "patience": 30, "seed": seed, "deterministic": True},
        "prepare_manifest_sha256": sha256(prepared / "prepare.json"),
        "prepare": prepare,
        "pretrained_weights": {
            "name": recipe["weights"],
            "sha256": sha256(Path(str(recipe["weights"]))),
        },
        "best_weights_sha256": sha256(best),
        "environment": {
            "python": platform.python_version(),
            "torch": torch.__version__,
            "cuda": torch.version.cuda,
            "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
            "ultralytics": ultralytics.__version__,
            "ultralytics_licence": "AGPL-3.0",
        },
        "run_dir": str(save_dir),
        "tracking": None
        if run_id is None
        else {
            "system": "mlflow",
            "experiment": "vision/"
            + (f"{args.campaign}/{args.task}" if args.campaign else args.task),
            "run_id": run_id,
        },
    }
    (save_dir / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
    return record


if __name__ == "__main__":
    main()
