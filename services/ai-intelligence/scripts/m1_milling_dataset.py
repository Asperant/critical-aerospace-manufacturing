"""Build a leakage-aware M1 dataset from the licensed Stiehl milling archive.

The source contains experimental tool-wear trajectories, not aerospace-factory
records. Wear labels are used only to define future threshold crossing and never
as model features.
"""

from __future__ import annotations

import csv
import hashlib
import math
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from ai_intelligence.predictive.dataset import (
    FeatureOrigin,
    FeatureValue,
    M1Dataset,
    M1Example,
    M1Outcome,
    M1Target,
    M1TargetKind,
    Partition,
    SplitManifest,
)

SOURCE_DOI = "10.17632/zpxs87bjt8.3"
SOURCE_ARCHIVE_SHA256 = (
    "86b7729f4b618188d6ac4fb9d9545d810b9d192689901078735ab9d94798138a"
)
SOURCE_FILELIST_SHA256 = (
    "a9d974cdadf6a00a847dd8ac05bd6ef65a08f927e32fa7356b3ae982f896b5cb"
)
WEAR_EVENT_THRESHOLD_UM = 150.0
FEATURE_SET_VERSION = "m1-stiehl-force-sensor-summary-v1"
LABEL_DEFINITION_VERSION = "m1-stiehl-vb-150um-contact-time-horizon-v1"
SPLIT_ID = "m1-stiehl-tool-held-out-v1"
HORIZONS_SECONDS = (60, 300, 900)
_FILENAME = re.compile(
    r"M(?P<machine>[1-3])T(?P<tool>[1-9])R(?P<run>[1-9][0-9]*)C(?P<contact>[0-9]+)VB(?P<wear>[0-9]+)\.h5\Z"
)
_SIGNAL_AXES = ("x", "y", "z")


class MillingDatasetError(ValueError):
    """The public milling archive is incomplete, malformed, or mismatched."""


def verify_source_archive(path: Path) -> str:
    """Hash the pinned Mendeley v3 archive and reject other bytes."""
    digest = hashlib.sha256()
    try:
        with path.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as error:
        raise MillingDatasetError("Mendeley source archive is unreadable") from error
    observed = digest.hexdigest()
    if observed != SOURCE_ARCHIVE_SHA256:
        raise MillingDatasetError("Mendeley source archive SHA-256 mismatch")
    return observed


def _split_for_tool(machine: int, tool: int) -> Partition:
    """Freeze one whole tool per machine into each development partition."""
    # The source allocates three consecutive tools to each machine. Keeping the
    # same within-machine ordinal in each partition leaves all three machines
    # represented while ensuring a tool trajectory never crosses a split.
    ordinal = tool - 1 - (machine - 1) * 3
    if not 0 <= ordinal < 3:
        raise MillingDatasetError("machine/tool assignment is outside source roster")
    return (Partition.TRAIN, Partition.VALIDATION, Partition.TEST)[ordinal]


def _read_scalar(group: Any, key: str) -> float:
    try:
        values = group[key][...].reshape(-1)
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise MillingDatasetError(
            f"HDF5 label {key} is missing or malformed"
        ) from error
    if len(values) != 1:
        raise MillingDatasetError(f"HDF5 label {key} must contain one scalar")
    value = float(values[0])
    if not math.isfinite(value):
        raise MillingDatasetError(f"HDF5 label {key} must be finite")
    return value


def _signal_summary(group: Any, signal_name: str) -> tuple[float, float, float]:
    try:
        # Each force channel is about 110k samples. One channel is materialized
        # at a time, keeping peak memory bounded to a few hundred KiB.
        values = group[signal_name][...].reshape(-1)
    except (KeyError, AttributeError, TypeError, ValueError) as error:
        raise MillingDatasetError(f"HDF5 signal {signal_name} is missing") from error
    if len(values) < 2:
        raise MillingDatasetError(f"HDF5 signal {signal_name} is too short")
    if not bool(values.dtype.kind in "iuf") or not bool((values == values).all()):
        raise MillingDatasetError(f"HDF5 signal {signal_name} is non-numeric or NaN")
    if not bool(abs(values).max() < float("inf")):
        raise MillingDatasetError(f"HDF5 signal {signal_name} contains infinity")

    # NumPy is a transitive h5py dependency and already part of the locked CI
    # toolchain. Import it locally so the production inference app has no HDF5
    # import-time dependency.
    import numpy as np

    mean = float(np.mean(values, dtype=np.float64))
    std = float(np.std(values, dtype=np.float64))
    rms = float(np.sqrt(np.mean(np.square(values, dtype=np.float64))))
    return mean, std, rms


def build_stiehl_m1_dataset(root: Path, archive_sha256: str) -> M1Dataset:
    """Validate a pinned extraction and create tool-held-out risk examples.

    ``root`` must contain the source ``filelist.csv`` and all referenced HDF5
    runs. Features summarize only force-sensor samples from the current run and
    cumulative contact time. The target is estimated VB >= 150 μm within 1, 5,
    or 15 minutes of accumulated cutting time. Source wear values are never
    copied to the feature map.
    """
    if archive_sha256 != SOURCE_ARCHIVE_SHA256:
        raise MillingDatasetError("source archive digest is not the pinned v3 digest")
    try:
        import h5py
    except ImportError as error:
        raise MillingDatasetError("install ai-intelligence[ml-m1-hdf5]") from error

    filelist = root / "filelist.csv"
    if not filelist.is_file():
        candidates = tuple(
            child / "filelist.csv" for child in root.iterdir() if child.is_dir()
        )
        if len(candidates) != 1 or not candidates[0].is_file():
            raise MillingDatasetError("source root must identify one filelist.csv")
        filelist = candidates[0]
        root = filelist.parent
    try:
        raw_filelist = filelist.read_bytes()
        with filelist.open("r", encoding="utf-8-sig", newline="") as source:
            rows = list(csv.DictReader(source))
    except (OSError, UnicodeError, csv.Error) as error:
        raise MillingDatasetError("source filelist.csv is unreadable") from error
    filelist_sha256 = hashlib.sha256(raw_filelist).hexdigest()
    if filelist_sha256 != SOURCE_FILELIST_SHA256:
        raise MillingDatasetError("source filelist.csv SHA-256 mismatch")
    required = {
        "filename",
        "machine",
        "tool",
        "run",
        "cumulated_tool_contact_time",
        "wear",
    }
    if not rows or set(rows[0]) != required:
        raise MillingDatasetError("source filelist.csv has an unexpected schema")

    records: dict[str, dict[str, Any]] = {}
    assignments: dict[str, Partition] = {}
    trajectory: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        filename = row["filename"]
        match = _FILENAME.fullmatch(filename)
        if match is None or filename in records:
            raise MillingDatasetError("source filename is invalid or duplicated")
        machine = int(row["machine"])
        tool = int(row["tool"])
        run = int(row["run"])
        contact = float(row["cumulated_tool_contact_time"])
        wear = float(row["wear"])
        if (
            int(match["machine"]) != machine
            or int(match["tool"]) != tool
            or int(match["run"]) != run
            or int(match["contact"]) != int(contact)
            or int(match["wear"]) != int(wear)
            or not math.isfinite(contact)
            or not math.isfinite(wear)
        ):
            raise MillingDatasetError("CSV labels disagree with source filename")
        group_id = f"{SOURCE_DOI}:machine-{machine}:tool-{tool}"
        partition = _split_for_tool(machine, tool)
        prior = assignments.setdefault(group_id, partition)
        if prior is not partition:
            raise MillingDatasetError("a tool trajectory crosses the frozen split")
        item = {
            "filename": filename,
            "machine": machine,
            "tool": tool,
            "run": run,
            "contact": contact,
            "wear": wear,
            "group_id": group_id,
            "partition": partition,
        }
        records[filename] = item
        trajectory[group_id].append(item)

    # Establish an estimated threshold-crossing time per physical tool from the
    # ordered source trajectory. The source reports interpolated labels between
    # microscope measurements; this label is therefore an estimate, not a fresh
    # measurement on every run.
    event_time: dict[str, float] = {}
    trajectory_end: dict[str, float] = {}
    for group_id, items in trajectory.items():
        items.sort(key=lambda item: (item["contact"], item["run"], item["filename"]))
        if any(
            items[index]["contact"] >= items[index + 1]["contact"]
            for index in range(len(items) - 1)
        ):
            raise MillingDatasetError("contact time must increase within each tool")
        trajectory_end[group_id] = items[-1]["contact"]
        crossings = [
            item["contact"] for item in items if item["wear"] >= WEAR_EVENT_THRESHOLD_UM
        ]
        if crossings:
            event_time[group_id] = crossings[0]

    split = SplitManifest.build(SPLIT_ID, "1", assignments)
    targets = tuple(
        M1Target(
            M1TargetKind.DEGRADATION_EVENT_WITHIN_HORIZON,
            f"m1-stiehl-vb-150um-{seconds}s-v1",
            LABEL_DEFINITION_VERSION,
        )
        for seconds in HORIZONS_SECONDS
    )
    examples: list[M1Example] = []
    for item in records.values():
        group_id = item["group_id"]
        observed_event = event_time.get(group_id)
        run_path = root / item["filename"]
        try:
            with h5py.File(run_path, "r") as source:
                labels = source["labels"]
                expected_labels = {
                    "machine": item["machine"],
                    "tool": item["tool"],
                    "run": item["run"],
                    "cumulated_tool_contact_time": item["contact"],
                    "wear": item["wear"],
                }
                for label_name, expected in expected_labels.items():
                    if _read_scalar(labels, label_name) != float(expected):
                        raise MillingDatasetError(
                            "HDF5 labels disagree with filelist.csv"
                        )
                sensor: Any = source["signals_sensor"]
                times = sensor["time_sensor"][...].reshape(-1)
                if len(times) < 2 or not bool((times == times).all()):
                    raise MillingDatasetError("sensor time vector is malformed")
                duration = float(times[-1] - times[0])
                if not math.isfinite(duration) or duration <= 0:
                    raise MillingDatasetError("sensor run duration must be positive")
                summaries = {
                    axis: _signal_summary(sensor, f"force_sensor_{axis}")
                    for axis in _SIGNAL_AXES
                }
        except OSError as error:
            raise MillingDatasetError(
                "source HDF5 run is missing or unreadable"
            ) from error

        prediction_seconds = item["contact"] + duration
        if item["wear"] >= WEAR_EVENT_THRESHOLD_UM or (
            observed_event is not None and prediction_seconds >= observed_event
        ):
            continue
        prediction_time = datetime(2000, 1, 1, tzinfo=UTC) + timedelta(
            seconds=prediction_seconds
        )
        feature_values: dict[str, FeatureValue] = {
            "cumulated_tool_contact_time_s": FeatureValue(
                item["contact"],
                prediction_time,
                FeatureOrigin.OBSERVED,
            )
        }
        for axis, (mean, std, rms) in summaries.items():
            for statistic, value in (("mean", mean), ("std", std), ("rms", rms)):
                feature_values[f"force_sensor_{axis}_{statistic}"] = FeatureValue(
                    value,
                    prediction_time,
                    FeatureOrigin.DERIVED_OBSERVED,
                    (
                        f"{SOURCE_DOI}:v3:{item['filename']}",
                        f"signals_sensor/force_sensor_{axis}",
                        "complete-current-run-summary-v1",
                    ),
                )
        outcomes: dict[str, M1Outcome] = {}
        for target, horizon in zip(targets, HORIZONS_SECONDS, strict=True):
            if (
                observed_event is not None
                and observed_event <= prediction_seconds + horizon
            ):
                outcomes[target.key] = M1Outcome(
                    True,
                    datetime(2000, 1, 1, tzinfo=UTC)
                    + timedelta(seconds=observed_event),
                )
            elif trajectory_end[group_id] >= prediction_seconds + horizon:
                outcomes[target.key] = M1Outcome(False)
            else:
                outcomes[target.key] = M1Outcome(None)
        examples.append(
            M1Example(
                sample_id=f"{SOURCE_DOI}:{item['filename']}",
                machine_id=f"M{item['machine']}",
                split_group_id=group_id,
                prediction_time=prediction_time,
                feature_cutoff_time=prediction_time,
                features=feature_values,
                outcomes=outcomes,
                operational_exposure=1.0,
                exposure_unit="milling_run",
            )
        )

    if not examples:
        raise MillingDatasetError("source contains no pre-threshold prediction rows")
    dataset_version = (
        f"m1-stiehl-milling-v3:sha256:{archive_sha256}:filelist:{filelist_sha256}"
    )
    return M1Dataset(
        dataset_version=dataset_version,
        feature_set_version=FEATURE_SET_VERSION,
        label_definition_version=LABEL_DEFINITION_VERSION,
        targets=targets,
        split_manifest=split,
        examples=tuple(examples),
    )
