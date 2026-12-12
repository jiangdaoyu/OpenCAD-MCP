import base64
import io
import json
import math
from pathlib import Path

import ezdxf
import pytest

from opencad.dxf import import_profile
from opencad.engine import build
from opencad.ir import Plan
from opencad.manufacture import package


def encode(source):
    return base64.b64encode(source).decode()


def request(doc, **opts):
    stream = io.StringIO()
    doc.write(stream)
    return import_profile(dict(dxf_base64=encode(stream.getvalue().encode()), thickness_mm=6.0, **opts))


def ring(units=4):
    doc = ezdxf.new("R2010", units=units)
    m = doc.modelspace()
    m.add_circle((20, 25), 12, dxfattribs={"layer": "CUT"})
    m.add_circle((20, 25), 4, dxfattribs={"layer": "CUT"})
    return doc


def test_exchange_actual_arc_section(tmp_path):
    original = build(Plan.model_validate_json(Path("examples/drawing_mount.json").read_bytes()))
    package(original, tmp_path, formats=["dxf"])
    result = import_profile(
        dict(dxf_base64=encode((tmp_path / "section.dxf").read_bytes()), thickness_mm=22)
    )
    assert result["loops"] == 3 and result["elevation_mm"] == pytest.approx(11)
    assert result["selected"] == {"0": 10} and result["excluded"] == {}
    plan = Plan.model_validate(result["plan"])
    recovered = build(plan)
    assert recovered.report["total"]["volume"] == pytest.approx(
        original.report["total"]["volume"], abs=1e-6
    )
    assert recovered.report["total"]["center"] == pytest.approx(
        original.report["total"]["center"], abs=1e-6
    )
    assert recovered.report["total"]["area"] == pytest.approx(original.report["total"]["area"], abs=1e-6)
    assert len([e for e in plan.features[0].args["entities"] if e["kind"] == "arc"]) == 4
    plan.parameters.update(thickness=15.0, c1_r=7.0, scale=2.0)
    updated = build(plan)
    assert updated.report["total"]["volume"] == pytest.approx(
        (result["area_mm2"] + math.pi * (64 - 49)) * 4 * 15
    )
    assert all(c["passed"] for c in updated.report["checks"])
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize("units,factor", [(1, 25.4), (4, 1), (5, 10), (6, 1000)])
def test_ring_exchange_units(units, factor):
    record = request(ring(units))
    assert record["area_mm2"] == pytest.approx(math.pi * 128 * factor**2)
    assert record["geometry"]["x"] == pytest.approx(24 * factor)
    assert record["geometry"]["bounds"][0][0] == pytest.approx(8 * factor)
    assert record["loops"] == 2


def test_mixed_model_and_paper_spaces():
    doc = ring()
    doc.modelspace().add_text("Do not import", dxfattribs={"layer": "NOTE"})
    doc.layout().add_line((0, 0), (1, 1), dxfattribs={"layer": "CUT"})
    with pytest.raises(ValueError, match="unsupported profile entity TEXT"):
        request(doc)
    record = request(doc, layers=["CUT"])
    assert record["selected"] == {"CUT": 2}
    assert record["excluded"] == {"other_layers": 1, "paper_space": 1}
    with pytest.raises(ValueError, match="empty contour layer"):
        request(doc, layers=["missing"])


def test_circles_and_parameter_budget():
    doc = ezdxf.new(units=4)
    model = doc.modelspace()
    model.add_lwpolyline([(0, 0), (80, 0), (80, 60), (0, 60)], close=True)
    for i in range(12):
        model.add_circle((5 + 5 * i, 18), 1.0)
    record = request(doc)
    assert record["area_mm2"] == pytest.approx(4800 - 12 * math.pi)
    assert len(record["verification"]) == 14
    assert record["plan"]["parameters"]["c12_y"] == 18.0


@pytest.mark.parametrize("normal,sense", [(1, 1), (-1, 1), (1, -1)])
def test_bulged_polyline_signed_arcs(normal, sense):
    d = ezdxf.new(units=4)
    points = [(0, 0, 0), (40, 0, sense), (40, 20, 0), (0, 20, sense)]
    d.modelspace().add_lwpolyline(
        points, format="xyb", close=True, dxfattribs={"extrusion": (0, 0, normal)}
    )
    record = request(d)
    expected = 800 + sense * math.pi * 100
    assert record["area_mm2"] == pytest.approx(expected)
    assert record["geometry"]["volume"] == pytest.approx(6 * expected)
    assert record["geometry"]["center"] == pytest.approx([normal * 20, 10, 3])


def test_shuffled_unoriented_mixed_major_arc():
    d = ezdxf.new(units=4)
    m = d.modelspace()
    m.add_line((0, 0), (0, -10))
    m.add_line((0, 0), (10, 0))
    m.add_arc((0, 0), 10, 0, 270)
    result = request(d)
    assert result["area_mm2"] == pytest.approx(75 * math.pi)
    assert result["geometry"]["volume"] == pytest.approx(450 * math.pi)


def test_unitless_and_inconsistent_header():
    with pytest.raises(ValueError, match="unitless"):
        request(ring(0))
    assert request(ring(0), units="cm")["geometry"]["x"] == pytest.approx(240)
    with pytest.raises(ValueError, match="disagree"):
        request(ring(4), units="in")
    with pytest.raises(ValueError, match="unsupported model-space"):
        request(ring(2))


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("open", "open or branched"),
        ("branch", "open or branched"),
        ("tilted", "vertical normal"),
        ("height", "coplanar"),
        ("weighted", "width"),
        ("insert", "INSERT"),
        ("thickness", "entity thickness"),
        ("disconnected", ""),
        ("crossed", ""),
        ("duplicate", ""),
        ("loop_budget", "60 circles"),
    ],
)
def test_reject_ambiguous_geometry(fault, reason):
    doc = ring()
    m = doc.modelspace()
    if fault == "open":
        m.add_line((0, 1), (0, 2))
    elif fault == "branch":
        m.add_lwpolyline([(0, 0), (1, 1), (2, 0)], close=True)
        m.add_line((0, 0), (1, 2))
    elif fault == "tilted":
        m.add_circle((0, 0, 0), 3, dxfattribs={"extrusion": (0, 1, 0)})
    elif fault == "height":
        m.add_circle((6, 7, 1), 3)
    elif fault == "weighted":
        m.add_lwpolyline([(0, 0), (1, 1), (2, 0)], close=True, dxfattribs={"const_width": 1})
    elif fault == "insert":
        m.add_blockref("external_profile", (0, 0))
    elif fault == "thickness":
        m.add_circle((0, 0, 0), 1, dxfattribs={"thickness": 3})
    elif fault == "disconnected":
        m.add_circle((100, 100), 1)
    elif fault == "crossed":
        m.add_circle((25, 25), 2)
    elif fault == "duplicate":
        m.add_circle((20, 25), 4)
    else:
        for i in range(59):
            m.add_circle((i, 0), 1)
    with pytest.raises(ValueError, match=reason or None):
        request(doc)


@pytest.mark.parametrize(
    "source",
    [
        b"invalid",
        b"\x00",
        b"0\nEOF\n",
        b"0\nSECTION\n2\nENTITIES\n0\nENDSEC\n0\nEOF\n",
        b"1\n" + b"A" * 5000 + b"\n0\nEOF\n",
    ],
    ids=["invalid", "nul", "no-sections", "no-entities", "oversize-tag"],
)
def test_reject_non_drawings(source):
    with pytest.raises(ValueError):
        import_profile(dict(dxf_base64=encode(source), thickness_mm=2))
