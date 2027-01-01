"""Opt-in parity check using the locked SV package and DEV images only."""

import importlib
import json
import os
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from conftest import REPO, as_ref, reference_for, request_for, store_with
from vision_service import parse_request

pytest.importorskip("onnxruntime")
cv2 = pytest.importorskip("cv2")
shadow = pytest.importorskip("vision_service.shadow")
ShadowDetector, _decode, _prepare = (
    shadow.ShadowDetector,
    shadow._decode,
    shadow._prepare,
)


def model_ref(data: bytes) -> dict[str, Any]:
    ref = reference_for(
        data,
        artifact_type="model_weights",
        content_type="application/octet-stream",
        format_version="onnx/17",
    )
    ref["storage"]["key"] = ref["storage"]["key"].replace(
        "inspection_image", "model_weights"
    )
    return ref


def test_wrong_model_never_returns_clean():
    ref = model_ref(b"wrong")
    detector = ShadowDetector(REPO, store_with(ref, b"wrong"), as_ref(ref))
    image = reference_for(b"bad")
    result = detector.inspect(
        parse_request(request_for(image)), store_with(image, b"bad")
    )
    assert result.outcome == "NOT_EVALUATED"
    assert result.reason == "MODEL_DIGEST_MISMATCH"


def test_missing_model():
    ref = model_ref(b"weights")
    detector = ShadowDetector(REPO, store_with(ref, b"corrupt"), as_ref(ref))
    assert detector.reason == "MODEL_UNAVAILABLE"
    assert detector.session is None


def test_threshold_nms_and_invalid_scores():
    out = np.array(
        [
            [
                [30, 30, 30, 30],
                [20] * 4,
                [12] * 4,
                [10] * 4,
                [0.8, 0.9, 0.1, 0.4],
                [0.1, 0.1, 0.3, 0.1],
            ]
        ],
        dtype=np.float32,
    )

    def decode():
        return _decode(out, ["spot", "scratch"], {"spot": 0.5, "scratch": 0.2}, 2, 4, 1)

    boxes = decode()
    assert [b.label for b in boxes] == ["spot", "scratch"]
    assert boxes[0].xyxy == (10, 7, 16, 12)
    assert boxes[0].score == pytest.approx(0.9)
    out[0, 4, 0] = np.nan
    with pytest.raises(ValueError):
        decode()


def test_letterbox_rgb_and_odd_padding():
    pixels = np.zeros((51, 100, 3), dtype=np.uint8)
    pixels[:, :, 0] = 255
    tensor, _, left, top = _prepare(pixels)
    assert (left, top) == (0, 62)
    assert tensor[0, :, top, 0].tolist() == [1, 0, 0]
    assert tensor[0, :, 0, 0] == pytest.approx([114 / 255] * 3)


@pytest.mark.skipif(
    not os.getenv("SV_MODEL") or not os.getenv("SV_DEV"),
    reason="needs local SV weights and DEV inputs",
)
def test_served_boxes_match_evaluator(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "services/vision-service/training"))
    evaluate = importlib.import_module("evaluate")
    from test_worker import Publisher, message, worker

    path = Path(os.environ["SV_MODEL"])
    data = path.read_bytes()
    ref = model_ref(data)
    detector = ShadowDetector(REPO, store_with(ref, data), as_ref(ref))
    assert detector.session is not None
    assert detector.session.get_providers() == ["CPUExecutionProvider"]
    predict = evaluate.onnx_detector(path, 256)
    count = 0
    images = sorted(Path(os.environ["SV_DEV"]).glob("*.png"))
    assert len(images) >= 12
    results = []
    for image in images:
        raw = image.read_bytes()
        source = reference_for(
            raw,
            context={
                "world_id": "world-production",
                "simulation_run_id": None,
                "branch_id": None,
            },
        )
        publisher = Publisher()
        instance = worker(publisher, store_with(source, raw))
        result = instance.inspect_shadow(message(request_for(source)), detector)
        assert not publisher.messages
        assert result.outcome == "EVALUATED"
        assert result.sha256 == detector.digest
        results.append({"image": image.name, **asdict(result)})
        expected = [
            (detector.classes[i], s, b)
            for i, s, b in predict(cv2.imread(str(image))).boxes
            if s >= detector.thresholds[detector.classes[i]]
        ]
        assert len(result.boxes) == len(expected)
        for box, (label, score, coords) in zip(result.boxes, expected, strict=True):
            assert box.label == label
            assert box.score == pytest.approx(score, abs=1e-5)
            assert box.xyxy == pytest.approx(coords, abs=0.01)
            count += 1
    assert count > 0
    print("matched boxes", count, "images", len(images))
    if path_out := os.getenv("SV_SHADOW_REPORT"):
        Path(path_out).write_text(
            json.dumps({"matched": count, "samples": results}, allow_nan=False)
        )


@pytest.mark.parametrize("case", ["oracle", "world"])
def test_shadow_rejects_inadmissible_request(case):
    from test_worker import Publisher, message, request_and_store, worker
    from vision_service import OracleTaintError, WorkerError

    ref = model_ref(b"wrong")
    detector = ShadowDetector(REPO, store_with(ref, b"wrong"), as_ref(ref))
    request, store = request_and_store()
    publisher = Publisher()
    if case == "oracle":
        request["artifact"]["classification"] = "RESTRICTED_ORACLE"
    else:
        request["world_id"] = "world-other"
        request["artifact"]["context"]["world_id"] = "world-other"
    with pytest.raises(OracleTaintError if case == "oracle" else WorkerError):
        worker(publisher, store).inspect_shadow(message(request), detector)
    assert not publisher.messages
