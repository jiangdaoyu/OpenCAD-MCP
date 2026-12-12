"""Geometric and layout evidence for the scaled engineering sheet."""

import math
import re
from pathlib import Path
from xml.etree import ElementTree as ET

import cadquery as cq
import pytest

from opencad.analysis import compound
from opencad.engine import build
from opencad.ir import Plan
from opencad.manufacture import drawing, package


def _plan():
    return Plan.model_validate_json(Path("examples/drawing_mount.json").read_text(encoding="utf-8"))


def _node(root, key):
    value = root.find(f".//*[@id='{key}']")
    assert value is not None, key
    return value


def _distance(line):
    return math.dist(
        (float(line.get("x1")), float(line.get("y1"))),
        (float(line.get("x2")), float(line.get("y2"))),
    )


def test_scaled_section_and_dimensions(tmp_path):
    plan = _plan()
    model = build(plan)
    package(model, tmp_path, ["drawing"])
    root = ET.parse(tmp_path / "drawing.svg").getroot()
    assert (root.get("width"), root.get("height")) == ("420mm", "297mm")
    title = " ".join(_node(root, "title-block").itertext())
    assert all(
        item in title for item in ("1:1", plan.name, plan.material.name, "C2", "mm", "THIRD ANGLE")
    )
    for axis, expected in (("x", 96), ("y", 56), ("z", 22), ("pitch", 60)):
        group = _node(root, "dim-" + axis)
        assert float(group.get("data-mm")) == pytest.approx(expected)
        assert len(group.findall("*[@data-role='extension']")) == 2
        assert len(group.findall("*[@data-role='arrow']")) == 2
        assert _distance(group.find("*[@data-role='dimension-line']")) == pytest.approx(expected)
    assert "Ø16.00 ±0.01" in list(_node(root, "dim-diameter").itertext())
    assert "0.03" in list(_node(root, "flatness").itertext())
    # The HLR front drawing must include both vertical silhouettes of each bore,
    # including a periodic cylinder seam omitted by some OCCT versions.
    hidden = _node(root, "front").find("*[@data-layer='hidden']").get("d")
    for x in (39, 55, 99, 115):
        assert f"M{x},213 {x},191" in hidden
    sx = _node(root, "detail-source")
    assert float(sx.get("cx")) == 47
    assert float(sx.get("cy")) == 84
    assert float(_node(root, "detail-target").get("r")) == pytest.approx(3 * float(sx.get("r")))
    assert _node(root, "detail-geometry").get("clip-path") == "url(#detail-clip)"
    section = _node(root, "section")
    cuts = section.findall("*[@fill='url(#hatch)']")
    assert len(cuts) == 3
    assert sum(float(path.get("data-area-mm2")) for path in cuts) == pytest.approx((96 - 2 * 16) * 22)
    assert "H1" in list(_node(root, "bores").itertext())
    # A-A plane runs through both actual bore centres.
    assert float(_node(root, "cut-plane").get("y1")) == float(sx.get("cy"))


def test_drawing_rebuild_and_xml_escaping(tmp_path):
    plan = _plan()
    plan.material.name = 'Alloy </text><script> & "review"'
    plan.parameters.update(length=100.0, bore=12.0, pitch=57.0)
    model = build(plan)
    path = tmp_path / "rebuild.svg"
    drawing(compound(model.parts), plan, path)
    root = ET.parse(path).getroot()
    assert root.find(".//{*}script") is None
    assert plan.material.name in list(_node(root, "title-block").itertext())
    for key, value in (("x", 100), ("diameter", 12), ("pitch", 57)):
        assert float(_node(root, "dim-" + key).get("data-mm")) == value
    assert float(_node(root, "detail-source").get("cx")) == pytest.approx(77 - 57 / 2)
    assert float(_node(root, "detail-target").get("r")) == pytest.approx(12 * 0.85 * 3)


@pytest.mark.parametrize(
    ("paper", "width", "height", "scale"), [("A2", 594, 420, 2.0), ("A4", 297, 210, 0.5)]
)
def test_hollow_cut_and_physical_scale(tmp_path, paper, width, height, scale):
    shape = cq.Workplane("XZ").circle(18).circle(9).extrude(40).val().translate((12, 6, 3))
    plan = _plan()
    plan.manufacturing["drawing"] = {"paper": paper, "hidden": False, "scale": scale}
    path = tmp_path / "cross.svg"
    drawing(shape, plan, path)
    root = ET.parse(path).getroot()
    assert (root.get("width"), root.get("height")) == (f"{width}mm", f"{height}mm")
    assert not root.findall(".//*[@data-layer='hidden']")
    face = _node(root, "section").find("*[@fill='url(#hatch)']")
    assert face.get("fill-rule") == "evenodd"
    assert face.get("d").count("Z") == 2
    assert float(face.get("data-area-mm2")) == pytest.approx(math.pi * (18**2 - 9**2))
    transform = root.find("{*}g").get("transform")
    factor = float(re.search(r"scale\(([^)]*)\)", transform).group(1))
    length = _distance(_node(root, "dim-y").find("*[@data-role='dimension-line']"))
    assert length * factor == pytest.approx(40 * scale)


@pytest.mark.parametrize(
    "settings",
    [
        {"paper": "A0"},
        {"scale": False},
        {"scale": 500},
        {"section_y": 56},
        {"unknown": 0},
        {"hidden": "yes"},
        {"revision": "<tspan>"},
        {"tolerances": {"x": -1}},
        {"tolerances": {"width": 0.01}},
        {"detail": {"center": [0, 0], "radius": 5, "magnification": 1}},
        {"detail": {"center": [1, 2, 3], "radius": 3}},
        {"detail": {"center": [48, 28], "radius": 1}},
        {"detail": {"center": [1111, 100], "radius": 1}},
        {"detail": {"center": [0, 0], "radius": 22}, "tolerances": {"diameter": 0.01}},
        {"gdt": {"type": "position", "surface": "+Z", "value": 0.03}},
        {"gdt": {"type": "flatness", "surface": "-Z", "value": 0.03}},
    ],
)
def test_invalid_settings_do_not_write(tmp_path, settings):
    plan = _plan()
    plan.manufacturing["drawing"] = settings
    path = tmp_path / "should-not-exist.svg"
    with pytest.raises(ValueError):
        drawing(cq.Solid.makeBox(96, 56, 22), plan, path)
    assert not path.exists()


def test_reject_missed_cut_and_ambiguous_surface(tmp_path):
    body = cq.Solid.makeBox(12, 10, 6)
    shape = cq.Compound.makeCompound([body, body.translate((0, 20, 0))])
    plan = _plan()
    plan.manufacturing = {}
    with pytest.raises(ValueError, match="misses"):
        drawing(shape, plan, tmp_path / "void.svg")
    plan.manufacturing = {
        "drawing": {"section_y": 5, "gdt": {"type": "flatness", "surface": "+Z", "value": 0.1}}
    }
    with pytest.raises(ValueError, match="unique planar"):
        drawing(shape, plan, tmp_path / "ambiguous.svg")
    plan.manufacturing = {"drawing": {"section_y": 5, "tolerances": {"pitch": 0.01}}}
    with pytest.raises(ValueError, match="exactly two"):
        drawing(shape, plan, tmp_path / "missing.svg")


def test_hatched_spline_section_area_uses_adaptive_integration(tmp_path):
    # Point symmetry about (20, 10) gives a mean height of exactly 10 mm.
    profile = [(2 * i, 10 + 7 * math.sin(i * math.pi / 2)) for i in range(21)]
    body = cq.Workplane("XZ").spline(profile).lineTo(40, 0).lineTo(0, 0).close().extrude(5).val()
    plan = _plan()
    plan.manufacturing = {}
    path = tmp_path / "wave.svg"
    drawing(body, plan, path)
    root = ET.parse(path).getroot()
    face = _node(root, "section").find("*[@fill='url(#hatch)']")
    assert float(face.get("data-area-mm2")) == pytest.approx(400.0, abs=1e-5)
    assert "400.00 mm²" in " ".join(_node(root, "bores").itertext())
