import importlib
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "training"))
_perf_record = importlib.import_module("perf_record")
build = _perf_record.build
load_bench = _perf_record.load_bench
summarize_review = _perf_record.summarize_review

HOST = {"cpu_model": "cpu-x", "logical_cpus": 8, "memory_gib": 30.0, "gpus": []}


def row(name, **kw):
    r = {
        "name": name, "sha256": "a" * 64, "provider": "CPUExecutionProvider",
        "cpu": "cpu-x", "ort": "1.32.0", "threads": 1, "batch": 1, "n": 20,
        "load_ms": 10.0, "first_ms": 20.0, "cold_ms": 30.0, "mean_ms": 5.0,
        "p95_ms": 6.0, "fps": 200.0, "peak_process_mib": 100.0, "times_ms": [5.0],
    }  # fmt: skip
    return r | kw


def test_record_is_bound_and_states_no_threshold(tmp_path):
    for i, n in enumerate(["b", "a"]):
        (tmp_path / f"{i}.json").write_text(json.dumps(row(n)))
    rec = build(load_bench(tmp_path), {}, HOST, "c" * 40)
    assert rec["hardware_profile"]["id"].startswith("HP-")
    assert rec["hardware_profile"]["onnxruntime"] == "1.32.0"
    assert [m["name"] for m in rec["models"]] == ["a", "b"]
    assert "times_ms" not in rec["models"][0]
    assert "threshold" not in json.dumps(rec).replace("no threshold", "")
    assert rec["release_commit"] == "c" * 40


def test_same_inputs_give_the_same_profile_id(tmp_path):
    (tmp_path / "x.json").write_text(json.dumps(row("a")))
    one = build(load_bench(tmp_path), {}, HOST, "c" * 40)
    two = build(load_bench(tmp_path), {}, HOST, "d" * 40)
    assert one["hardware_profile"]["id"] == two["hardware_profile"]["id"]
    assert (
        build(load_bench(tmp_path), {}, HOST | {"logical_cpus": 4}, "c")[
            "hardware_profile"
        ]["id"]
        != one["hardware_profile"]["id"]
    )


@pytest.mark.parametrize(
    ("other", "message"),
    [
        ({"ort": "1.30.0"}, "mixed ort"),
        ({"cpu": "cpu-y"}, "mixed cpu"),
    ],
)
def test_mixed_environments_are_refused(tmp_path, other, message):
    (tmp_path / "1.json").write_text(json.dumps(row("a")))
    (tmp_path / "2.json").write_text(json.dumps(row("b", **other)))
    with pytest.raises(ValueError, match=message):
        build(load_bench(tmp_path), {}, HOST, "c")


def test_other_host_and_non_protocol_rows_are_refused(tmp_path):
    (tmp_path / "1.json").write_text(json.dumps(row("a")))
    with pytest.raises(ValueError, match="this host"):
        build(load_bench(tmp_path), {}, HOST | {"cpu_model": "other"}, "c")
    (tmp_path / "2.json").write_text(json.dumps(row("b", threads=4)))
    with pytest.raises(ValueError, match="not a protocol"):
        load_bench(tmp_path)


def test_review_summary_drops_per_frame_rows(tmp_path):
    f = tmp_path / "r.json"
    f.write_text(
        json.dumps(
            {
                "provider": "CUDAExecutionProvider", "warmup": 2, "patchcore": "p",
                "runs": [{"model": "m", "seed": 1, "classifier_ms": 1, "patch_ms": 2,
                          "mean_ms": 3, "p95_ms": 4, "fps": 5, "rows": [[1], [2]]}],
            }
        )
    )  # fmt: skip
    s = summarize_review(f)
    assert s["runs"][0]["frames"] == 2 and "rows" not in s["runs"][0]
