"""Reopen the emitted DXF and verify dimensions against the unfolded B-Rep."""

import csv
from math import dist, pi, sqrt

import ezdxf
import pytest

from opencad.analysis import interference
from opencad.engine import build
from opencad.fabrication import fabricate, rectangular_frame
from opencad.ir import Plan


def _read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def _feature(name, op, inputs=(), **args):
    return {"id": name, "op": op, "inputs": list(inputs), "args": args}


@pytest.mark.parametrize("k", [0.42, 0.5])
def test_enclosure_layout_from_transformed_brep(tmp_path, k):
    model = build(
        Plan.model_validate(
            {
                "name": "Panel",
                "parameters": {"w": 142, "k": k},
                "features": [
                    _feature(
                        "panel",
                        "mechanical",
                        kind="sheet_enclosure",
                        params={"width": "=w", "depth": 92, "height": 57, "radius": 3, "thickness": 2},
                    ),
                    _feature(
                        "rotated", "instance", ["panel"], offset=[5, 6, 7], angle=52, axis=[1, 1, 1]
                    ),
                    _feature("assembly", "assembly", ["rotated"]),
                ],
                "manufacturing": {"sheet_k_factor": "=k"},
            }
        )
    )
    for existing in ("bom.csv", "flat.dxf", "section.dxf"):
        (tmp_path / existing).write_text("preserve", encoding="utf-8")
    fabricate(model, tmp_path)
    for existing in ("bom.csv", "flat.dxf", "section.dxf"):
        assert (tmp_path / existing).read_text(encoding="utf-8") == "preserve"
    assert not _read(tmp_path / "holes.csv")  # Vent half-cylinders and bends are excluded.
    cover, tray = _read(tmp_path / "sheet_blanks.csv")
    assert cover["component"] == "assembly.rotated.cover"
    assert tray["component"] == "assembly.rotated.tray"
    doc = ezdxf.readfile(tmp_path / "sheets.dxf")
    assert doc.units == ezdxf.units.MM
    assert not doc.audit().has_errors
    cuts = doc.modelspace().query('LWPOLYLINE[layer=="CUT"]')
    lines = doc.modelspace().query('LINE[layer=="BEND"]')
    assert len(cuts) == 8 and all(c.closed for c in cuts)
    assert len(lines) == 4
    allowance = pi / 2 * (3 + 2 * k)
    straight = 57 - 4 - 6 - 0.2
    length = 92 - 10 + 2 * (straight + allowance)
    span = 142 - 10 - 0.4
    assert float(cover["length_mm"]) == pytest.approx(length)
    assert float(cover["span_mm"]) == pytest.approx(span)
    assert float(tray["layout_x_mm"]) == pytest.approx(length + 10)
    for i, row in enumerate((cover, tray)):
        for j in range(2):
            line = lines[2 * i + j]
            x = float(row[f"bend{j + 1}_x_mm"])
            assert line.dxf.start.x == pytest.approx(x)
            assert line.dxf.end.x == pytest.approx(x)
            assert line.dxf.end.y == pytest.approx(float(row["span_mm"]))
    assert lines[0].dxf.start.x == pytest.approx(straight + allowance / 2)
    outlines = [poly for poly in cuts if not poly.has_arc]
    assert len(outlines) == 2
    assert max(x for x, y in outlines[0].get_points("xy")) == pytest.approx(length)
    assert max(y for x, y in outlines[0].get_points("xy")) == pytest.approx(span)
    areas = []
    for i, slot in enumerate(poly for poly in cuts if poly.has_arc):
        arcs = [v for v in slot.virtual_entities() if v.dxftype() == "ARC"]
        assert len(arcs) == 2
        r = span * 0.03 / 2
        assert all(a.dxf.radius == pytest.approx(r) for a in arcs)
        assert all(a.dxf.center.y == pytest.approx(span * (0.5 + (i - 2.5) / 9)) for a in arcs)
        a, b = sorted(v.dxf.center.x for v in arcs)
        assert b - a + 2 * r == pytest.approx(92 * 0.34)
        assert b + a == pytest.approx(length)
        areas.append((b - a) * 2 * r + pi * r * r)
    assert len(areas) == 6
    if k == 0.5:
        assert (length * span - sum(areas)) * 2 == pytest.approx(
            model.parts[cover["component"]].Volume()
        )
        area = float(tray["length_mm"]) * float(tray["span_mm"])
        assert area * 2 == pytest.approx(model.parts[tray["component"]].Volume())


def test_bore_table_with_blind_step_and_open_notch(tmp_path):
    plan = Plan.model_validate(
        {
            "name": "TestPlate",
            "origin": [3, 5, 7],
            "features": [
                _feature("block", "box", length=30, width=30, height=10),
                _feature("drill", "cylinder", radius=2, height=10),
                _feature("blind", "translate", ["drill"], offset=[10, 10, 3]),
                _feature("bored", "cut", ["block", "blind"]),
                _feature("notch", "translate", ["drill"], offset=[0, 10, 0]),
                _feature("cutout", "cut", ["bored", "notch"]),
                _feature("counter", "cylinder", radius=4, height=4),
                _feature("step", "translate", ["counter"], offset=[10, 10, 7]),
                _feature("plate", "cut", ["cutout", "step"]),
                _feature("side", "instance", ["plate"], offset=[0, 0, 0], axis=[0, 1, 0], angle=90),
            ],
        }
    )
    fabricate(build(plan), tmp_path)
    first, second = _read(tmp_path / "holes.csv")
    for row, start, end, diameter in [(first, 6, 10, 4), (second, 10, 13, 8)]:
        assert row["component"] == "side"
        assert float(row["diameter_mm"]) == diameter
        assert float(row["segment_length_mm"]) == end - start
        assert tuple(float(row[f"{axis}1_mm"]) for axis in "xyz") == pytest.approx((start, 15, -3))
        assert tuple(float(row[f"{axis}2_mm"]) for axis in "xyz") == pytest.approx((end, 15, -3))


def test_flange_omits_external_cylinder(tmp_path):
    model = build(Plan(name="Disk", features=[_feature("plate", "mechanical", kind="flange")]))
    fabricate(model, tmp_path)
    rows = _read(tmp_path / "holes.csv")
    assert [float(r["diameter_mm"]) for r in rows] == [6] * 6 + [24]
    assert not (tmp_path / "cut_list.csv").exists()
    for r in rows[:-1]:
        assert dist((float(r["x1_mm"]), float(r["y1_mm"])), (0, 0)) == pytest.approx(29)


def test_round_stock_grouping_and_formula_escaping(tmp_path):
    model = build(
        Plan.model_validate(
            {
                "name": "Rails",
                "material": {"name": "+sample"},
                "features": [
                    _feature("stock", "mechanical", kind="pipe"),
                    _feature(
                        "other", "instance", ["stock"], angle=45, axis=[1, 0, 0], offset=[100, 0, 0]
                    ),
                    _feature("support", "assembly", ["stock", "other"]),
                ],
            }
        )
    )
    fabricate(model, tmp_path)
    (row,) = _read(tmp_path / "cut_list.csv")
    assert row["material"] == "'+sample"
    assert row["section"] == "round"
    assert row["components"] == "support.other.body support.stock.body"
    assert float(row["outer_mm"]) == 32 and float(row["wall_mm"]) == 2
    assert int(row["quantity"]) == 2 and float(row["total_mm"]) == 240
    holes = _read(tmp_path / "holes.csv")
    assert len(holes) == 2
    assert all(float(h["diameter_mm"]) == 28 for h in holes)
    assert float(holes[0]["y1_mm"]) == pytest.approx(-120 / sqrt(2))


@pytest.mark.parametrize("width", [600, 680])
def test_rhs_butt_frame(tmp_path, width):
    plan = rectangular_frame()
    plan.parameters["width"] = float(width)
    model = build(plan)
    assert not interference(model.parts)["interference"]
    assert model.report["total"]["x"] == pytest.approx(width)
    fabricate(model, tmp_path)
    post, rail = _read(tmp_path / "cut_list.csv")
    assert float(post["length_mm"]) == 400
    assert float(rail["length_mm"]) == width - 60
    for row in (post, rail):
        assert row["section"] == "rectangular"
        assert row["quantity"] == "2"
        assert float(row["outer_mm"]) == 30
        assert float(row["secondary_mm"]) == 20
        assert float(row["wall_mm"]) == 2
    assert model.report["total"]["volume"] == pytest.approx((30 * 20 - 26 * 16) * 2 * (400 + width - 60))


def test_invalid_weldment_requests_and_existing_files(tmp_path):
    with pytest.raises(ValueError):
        rectangular_frame(wall=12)
    model = build(Plan(name="Disk", features=[_feature("d", "mechanical", kind="flange")]))
    for members in (["d.body"], ["unknown"], ["d.body", "d.body"], "d.body"):
        model.plan.manufacturing = {"weldment_members": members}
        with pytest.raises(ValueError):
            fabricate(model, tmp_path)
    model.plan.manufacturing = {}
    (tmp_path / "holes.csv").write_text("existing", encoding="utf-8")
    with pytest.raises(FileExistsError):
        fabricate(model, tmp_path)
    assert (tmp_path / "holes.csv").read_text(encoding="utf-8") == "existing"


def test_package_and_stale_assembly_rejection(tmp_path):
    from opencad.manufacture import package

    features = [
        _feature("box", "mechanical", kind="sheet_enclosure", params={"width": "=length"}),
        _feature("moved", "translate", ["box"], offset=[10, 20, -12]),
    ]
    plan = Plan(name="Case", features=features, parameters={"length": 120.0}, exports=["dxf"])
    model = build(plan)
    result = package(model, tmp_path / "case")
    assert {"sheets.dxf", "holes.csv", "sheet_blanks.csv", "section.dxf", "bom.csv"} <= result[
        "sha256"
    ].keys()
    plan.parameters["length"] = 140.0
    with pytest.raises(ValueError, match="volume"):
        fabricate(model, tmp_path)


@pytest.mark.parametrize("other_name", [" +GradeB", "GradeA"])
def test_cut_list_keeps_materials_separate(tmp_path, other_name):
    # Four members of identical section and length. Opposite sides use distinct materials.
    data = rectangular_frame(width=460, height=400).model_dump(mode="json")
    other = {"name": other_name, "density_kg_m3": 2500 if other_name == "GradeA" else 7500}
    data.update(
        version="1.1",
        material={"name": "GradeA", "density_kg_m3": 7500},
        component_materials={"frame.left": other, "frame.right": other},
    )
    model = build(Plan.model_validate(data))
    fabricate(model, tmp_path)
    rows = _read(tmp_path / "cut_list.csv")
    assert len(rows) == 2
    by_members = {r["components"]: r for r in rows}
    assert by_members["frame.left frame.right"]["material"] == (
        "' +GradeB" if other_name != "GradeA" else "GradeA"
    )
    assert by_members["frame.lower frame.upper"]["material"] == "GradeA"
    assert all(int(r["quantity"]) == 2 and float(r["total_mm"]) == 800 for r in rows)
