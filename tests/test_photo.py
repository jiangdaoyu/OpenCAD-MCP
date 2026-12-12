import base64
import json
import math
from io import BytesIO
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from opencad.engine import build
from opencad.ir import Plan
from opencad.photo import fit_plate
from opencad.viewer import render_multiview


CAL = dict(calibration=[[10, 10], [110, 10]], scale_mm=50)
VIEW = dict(
    projection="orthographic",
    width_px=240,
    height_px=160,
    mm_per_pixel=0.5,
    right_axis=[1, 0, 0],
    up_axis=[0, 1, 0],
    toward_camera=[0, 0, 1],
    center_px=[119.5, 79.5],
    world_center_mm=[0, 0, 10],
)


def encode(array, format="PNG"):
    stream = BytesIO()
    Image.fromarray(array).save(stream, format, quality=95)
    return base64.b64encode(stream.getvalue()).decode()


def plate():
    y, x = np.ogrid[:160, :240]
    face = (20 <= x) & (x < 220) & (20 <= y) & (y < 140)
    return face, x, y


@pytest.mark.parametrize("format,light", [("PNG", False), ("JPEG", True)])
def test_black_white_plate(format, light):
    face, x, y = plate()
    face &= (x - 60) ** 2 + (y - 60) ** 2 > 12**2
    image = encode((face == light).astype("uint8") * 255, format)
    fitted = fit_plate(image, 7, name="sample", **CAL)
    assert fitted["status"] == "candidate"
    assert fitted["size"] == [240, 160]
    assert not fitted["ambiguities"]
    assert fitted["scale"]["relative_error"] is None
    assert fitted["scale"]["endpoint_relative_bound"] == pytest.approx(
        math.sqrt(2) / (100 - math.sqrt(2))
    )
    outline = fitted["outline"]
    assert outline["lower_left_px"] == [19.5, 139.5]
    assert outline["upper_right_px"] == [219.5, 19.5]
    assert outline["length_mm"] == 100 and outline["width_mm"] == 60
    assert outline["corner_radius_mm"] == 0
    (hole,) = fitted["holes"]
    assert hole["center_px"] == pytest.approx([60, 60], abs=0.01)
    assert [hole["x_mm"], hole["y_mm"]] == pytest.approx([20.25, 39.75])
    assert hole["radius_mm"] == pytest.approx(6, abs=0.12)
    plan = Plan.model_validate(fitted["plan"])
    assert plan.assumptions == fitted["assumptions"]
    assert plan.name == "sample" and plan.parameters["thickness"] == 7
    assert [feature.op for feature in plan.features] == ["box", "cylinder", "translate", "cut"]
    original = build(plan)
    assert not original.parts["cut1"].isInside((20.25, 39.75, 3.5))
    plan.parameters.update(h1_x=35.0, h1_radius=4.0)
    changed = build(plan)
    assert changed.parts["cut1"].isInside((20.25, 39.75, 3.5))
    assert not changed.parts["cut1"].isInside((35, 39.75, 3.5))
    assert changed.report["total"]["volume"] == pytest.approx((6000 - math.pi * 16) * 7)


@pytest.mark.parametrize(
    "example,thickness,pitch,radius", [("drawing_mount", 22, 60, 8), ("plate", 8, 68, 5)]
)
def test_real_occt_render_to_editable_plate(tmp_path, example, thickness, pitch, radius):
    sample = Path(__file__).parents[1] / "examples" / f"{example}.json"
    original = build(Plan.model_validate_json(sample.read_bytes()))
    views = render_multiview(original.parts, tmp_path, width=960)
    data = base64.b64encode((tmp_path / "top.png").read_bytes()).decode()
    # No original plan, known planar dimensions or feature descriptors reach the fitter.
    result = fit_plate(data, thickness, view=views["top"])
    json.dumps(result, allow_nan=False)
    assert result["status"] == "candidate", result["ambiguities"]
    outline, holes = result["outline"], result["holes"]
    assert outline["length_mm"] == pytest.approx(96, abs=0.15)
    assert outline["width_mm"] == pytest.approx(56, abs=0.15)
    assert outline["corner_radius_mm"] == pytest.approx(6, abs=0.2)
    assert outline["world_lower_left_xy_mm"] == pytest.approx([0, 0], abs=0.1)
    assert outline["edge_inset_px"] == 0.5
    assert len(holes) == 2
    for hole, x in zip(holes, [48 - pitch / 2, 48 + pitch / 2]):
        assert [hole["x_mm"], hole["y_mm"]] == pytest.approx([x, 28], abs=0.1)
        assert hole["world_xy_mm"] == pytest.approx([x, 28], abs=0.1)
        assert hole["radius_mm"] == pytest.approx(radius, abs=0.1)
        assert hole["rms_px"] < 0.5
    plan = Plan.model_validate(result["plan"])
    model = build(plan)
    p = plan.parameters
    area = p["length"] * p["width"] - (4 - math.pi) * p["corner_radius"] ** 2
    area -= math.pi * (p["h1_radius"] ** 2 + p["h2_radius"] ** 2)
    assert model.report["total"]["volume"] == pytest.approx(area * thickness, rel=1e-7)
    assert model.report["total"]["volume"] == pytest.approx(
        original.report["total"]["volume"], rel=0.005
    )
    with pytest.raises(ValueError, match="top view"):
        fit_plate(data, thickness, view=views["iso"])


def test_calibration_and_conflict():
    face, _, _ = plate()
    data = encode(face.astype("uint8") * 255)
    result = fit_plate(data, 2, view=VIEW, **CAL)
    assert result["status"] == "candidate"
    assert result["holes"] == []
    assert result["scale"]["relative_error"] == 0
    assert result["outline"]["world_lower_left_xy_mm"] == [-50, -30]
    assert [f["op"] for f in result["plan"]["features"]] == ["box"]
    result = fit_plate(data, 2, view=VIEW, calibration=CAL["calibration"], scale_mm=51)
    assert result["status"] == "ambiguous"
    assert result["plan"] is None and result["outline"] is None
    assert result["scale"]["span_error_mm"] == 1
    assert result["scale"]["relative_error"] == pytest.approx(1 / 51)
    assert result["scale"]["endpoint_span_bound_mm"] == pytest.approx(math.sqrt(2) / 2)
    assert "conflicts" in result["ambiguities"][0]


@pytest.mark.parametrize(
    "case",
    [
        "blank",
        "many",
        "cropped",
        "slot",
        "notch",
        "tiny",
        "square",
        "disk",
        "marked",
        "pocket",
        "skew",
        "thin_edge",
        "thin_web",
        "hole_count",
    ],
)
def test_ambiguous_reference_does_not_emit_plan(case):
    face, x, y = plate()
    if case == "blank":
        face[:] = False
    elif case == "many":
        face[5:15, 5:15] = True
    elif case == "cropped":
        face[:20, 20:220] = True
    elif case == "slot":
        face &= (x - 60) ** 2 + 4 * (y - 60) ** 2 > 24**2
    elif case == "notch":
        face[40:60, :40] = False
    elif case == "tiny":
        face[50:54, 50:54] = False
    elif case == "square":
        face[40:48, 60:68] = False
    elif case == "disk":
        face = (x - 120) ** 2 + (y - 80) ** 2 <= 50**2
    elif case == "skew":
        face &= x > y / 2
    elif case == "thin_edge":
        face &= (x - 33) ** 2 + (y - 60) ** 2 > 12**2
    elif case == "thin_web":
        for cx in [60, 86]:
            face &= (x - cx) ** 2 + (y - 60) ** 2 > 12**2
    elif case == "hole_count":
        face &= (x % 20 - 10) ** 2 + (y % 20 - 10) ** 2 > 5**2
    array = np.where(face, 0, 255).astype("uint8")
    if case in ("marked", "pocket"):
        array[(x - 60) ** 2 + (y - 60) ** 2 <= 15**2] = 70 if case == "marked" else 180
    result = fit_plate(encode(array), 5, **CAL)
    assert result["status"] == "ambiguous" and result["ambiguities"]
    assert result["plan"] is None and result["holes"] == [] and result["outline"] is None


@pytest.mark.parametrize(
    "options",
    [
        {},
        dict(view={**VIEW, "width_px": 250}),
        dict(view={**VIEW, "mm_per_pixel": math.nan}),
        dict(view={**VIEW, "up_axis": [0, -1, 0]}),
        dict(view={**VIEW, "center_px": [0, 170]}),
        dict(scale_mm=50),
        dict(calibration=[[1, 1], [12, 12]], scale_mm=10),
        dict(calibration=[[0, 0], [240, 160]], scale_mm=50),
        dict(calibration=[[1, 1], [100, 50]]),
        dict(calibration=[[1, 1], [100, False]], scale_mm=10),
        dict(**CAL, thickness_mm=-1),
        dict(**CAL, thickness_mm=True),
        dict(**CAL, name="unsafe/plan"),
    ],
)
def test_invalid_calibration_and_metadata(options):
    face, _, _ = plate()
    with pytest.raises(ValueError):
        fit_plate(encode(face.astype("uint8")), **{"thickness_mm": 3, **options})


def test_input_is_bounded_and_upright():
    stream = BytesIO()
    orientation = Image.Exif()
    orientation[274] = 6
    Image.new("RGB", (240, 160)).save(stream, "JPEG", exif=orientation)
    for data in (
        "not base64",
        base64.b64encode(b"not an image").decode(),
        base64.b64encode(stream.getvalue()).decode(),
        encode(np.zeros((1, 16385), dtype="uint8")),
        encode(np.zeros((100, 100, 4), dtype="uint8")),
        encode(np.zeros((100, 100), dtype="uint8"), "GIF"),
    ):
        with pytest.raises(ValueError):
            fit_plate(data, 3, **CAL)
