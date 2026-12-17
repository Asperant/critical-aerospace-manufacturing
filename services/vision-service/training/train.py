"""Train an Ultralytics YOLO model on a prepared split (WP-VIS-002).

Runs in the separate training environment. Ultralytics is AGPL-3.0 (accepted for
this project); its licence is recorded in every ModelPackage built from these runs.
Training reads only ``train``/``val`` (TRAIN/CALIBRATION) produced by prepare.py;
the FINAL_TEST copy lives in ``final_eval`` and is never passed here.

Writes ``train-record.json`` next to the run: recipe, seed, prepare manifest hash,
pretrained weight hash, package versions and the best-weight hash.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path

import torch
import ultralytics
from ultralytics import YOLO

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
    args = parser.parse_args()
    recipe = RECIPES[args.task]
    prepared: Path = args.prepared
    if args.task == "ksdd2-classify":
        data = str(prepared / "data")
    else:
        data = str(prepared / "data.yaml")
    model = YOLO(recipe["weights"])
    result = model.train(
        data=data,
        imgsz=recipe["imgsz"],
        epochs=recipe["epochs"],
        batch=recipe["batch"],
        patience=30,
        seed=SEED,
        deterministic=True,
        workers=4,
        project=str(args.runs),
        name=args.task,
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
        "recipe": {**recipe, "patience": 30, "seed": SEED, "deterministic": True},
        "prepare_manifest_sha256": sha256(prepared / "prepare.json"),
        "prepare": json.loads((prepared / "prepare.json").read_text()),
        "pretrained_weights": {
            "name": recipe["weights"],
            "sha256": sha256(Path(recipe["weights"])),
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
    }
    (save_dir / "train-record.json").write_text(json.dumps(record, indent=1) + "\n")
    print(json.dumps(record, indent=1))


if __name__ == "__main__":
    main()
