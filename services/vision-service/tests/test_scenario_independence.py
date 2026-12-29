"""WP-VIS-007: perception is a function of the pixels, never of a scenario.

Item 67 #101/#104 forbid triggering the loop from scenario identifiers or boolean
defect labels. These tests pin the Vision side: identifiers that look like scenario or
fault names change nothing about the observation's perceptual content, different
pixels do, and label-like request fields are refused at the boundary.
"""

from typing import Any

import numpy as np
import pytest
from conftest import encode_png, gray, reference_for, request_for, store_with, textured
from numpy.typing import NDArray
from vision_service import RequestError, inspect, parse_request

PERCEPTUAL = (
    "outcome",
    "defects",
    "image_anomaly_score",
    "review_required",
    "data_quality",
    "pipeline_identity",
)
OBSERVATION_ID = "6d1f0a52-3c7e-4b9a-8f21-0e4d5c6b7a81"


def planted() -> NDArray[np.float64]:
    image = textured()
    image[30:33, 20:26] = 1.0
    return image


def observe(data: bytes, clock: Any, **request_overrides: Any) -> dict[str, Any]:
    ref = reference_for(data)
    work = parse_request(request_for(ref, **request_overrides))
    return inspect(
        work, store_with(ref, data), observation_id=OBSERVATION_ID, clock=clock
    )


def perception(observation: dict[str, Any]) -> dict[str, Any]:
    return {key: observation[key] for key in PERCEPTUAL}


@pytest.mark.parametrize("pixels", [planted, textured], ids=["defect", "clean"])
def test_identifiers_never_change_perception(clock: Any, pixels: Any) -> None:
    data = encode_png(gray(pixels()))
    plain = observe(data, clock)
    scenario_like = observe(
        data,
        clock,
        inspection_request_id="AV-SCEN-01-GS-01-crack",
        inspection_run_id="E2E-01-expected-defect",
        subject={
            "lot_id": "SCENARIO-GS-01",
            "lot_revision": "oracle-fault-OF-7",
            "serialized_component_id": "CRACK-AT-X20-Y30",
            "serialized_component_revision": "defect-true",
            "route_visit_id": "V-99",
        },
    )
    assert perception(plain) == perception(scenario_like)
    assert plain["subject"] != scenario_like["subject"]


def test_pixels_alone_decide_the_outcome(clock: Any) -> None:
    clean = observe(encode_png(gray(textured())), clock)
    defect = observe(encode_png(gray(planted())), clock)
    assert clean["outcome"] == "NO_DEFECT_CANDIDATES"
    assert defect["outcome"] == "DEFECT_CANDIDATES"
    assert perception(clean) != perception(defect)


@pytest.mark.parametrize(
    "field",
    [
        "has_defect",
        "expected_outcome",
        "defect_present",
        "scenario_id",
        "trigger_incident",
        "disposition",
    ],
)
def test_label_like_request_fields_are_refused(field: str) -> None:
    ref = reference_for(encode_png(gray(textured())))
    with pytest.raises(RequestError):
        parse_request(request_for(ref, **{field: True}))
