"""Independent analytic checks for heterogeneous, placed CAD-IR 1.1 components."""

import csv
import json

import pytest

from opencad.engine import build
from opencad.freecad import _request
from opencad.ir import Plan
from opencad.manufacture import package
from opencad.native.compile import compile_plan
from opencad.native.protocol import Submit


FIRST = {"name": "Light", "density_kg_m3": 1000}
SECOND = {"name": "Heavy", "density_kg_m3": 3000}
BOX = {"id": "base", "op": "box", "args": {"length": 10, "width": 20, "height": 30}}


def pair(**updates):
    return Plan.model_validate(
        {
            "name": "Fixture",
            "version": "1.1",
            "origin": [10, 20, 30],
            "features": [
                BOX,
                {"id": "copy", "op": "instance", "inputs": ["base"], "args": {"offset": [40, -10, 20]}},
                {"id": "pair", "op": "assembly", "inputs": ["base", "copy"]},
            ],
            "material": FIRST,
            "component_materials": {"pair.copy": SECOND},
            **updates,
        }
    )


def test_parallel_axis_tensor_and_independent_centers():
    plan = pair(
        checks=[
            {"metric": "mass", "target": 0.024, "tolerance": 1e-12},
            {"metric": "mass", "component": "pair.copy", "target": 0.018, "tolerance": 1e-12},
        ]
    )
    report = build(plan).report
    assert all(c["passed"] for c in report["checks"])
    rows = report["components"]
    assert rows["pair.base"]["material"] == FIRST
    assert rows["pair.copy"]["material"] == SECOND
    assert rows["pair.base"]["mass_center"] == pytest.approx([15, 30, 45])
    assert rows["pair.copy"]["mass_center"] == pytest.approx([55, 20, 65])
    total = report["total"]
    assert total["mass_complete"] and total["mass"] == pytest.approx(0.024)
    assert total["missing_density"] == [] and total["non_solid"] == []
    assert total["center"] == pytest.approx([35, 25, 55])
    assert total["mass_center"] == pytest.approx([45, 22.5, 60])
    # Each block has inertia m/12 * diag(1300,1000,500). The two-body shift
    # uses reduced mass 0.0045 kg and relative displacement (40,-10,20) mm.
    expected = [[4.85, 1.8, -3.6], [1.8, 11, 0.9], [-3.6, 0.9, 8.65]]
    for row, reference in zip(total["inertia_kg_mm2"], expected, strict=True):
        assert row == pytest.approx(reference, abs=1e-10)


def test_rotated_component_inertia_uses_world_axes():
    plan = pair(
        features=[
            BOX,
            {
                "id": "rotated",
                "op": "instance",
                "inputs": ["base"],
                "args": {"angle": 45, "offset": [10, 0, 0]},
            },
        ],
        component_materials={"rotated": FIRST},
    )
    report = build(plan).report
    total = report["total"]
    assert total["mass_center"] == pytest.approx(total["center"])
    assert total["mass"] == pytest.approx(0.006)
    for measured, expected in zip(
        total["inertia_kg_mm2"], [[0.575, 0.075, 0], [0.075, 0.575, 0], [0, 0, 0.25]], strict=True
    ):
        assert measured == pytest.approx(expected, abs=1e-10)
    assert "mass_complete" not in report["components"]["rotated"]


def test_distant_placement_does_not_distort_inertia():
    origin = build(pair()).report["total"]
    moved = build(pair(origin=[100_000_010, 20, 30])).report["total"]
    assert moved["mass_center"] == pytest.approx([100_000_045, 22.5, 60], rel=0, abs=1e-7)
    for row, reference in zip(moved["inertia_kg_mm2"], origin["inertia_kg_mm2"], strict=True):
        assert row == pytest.approx(reference, abs=1e-8)


def test_missing_density_preserves_individual_results_and_blocks_total_checks(tmp_path):
    override = {"pair.copy": {"name": "To select"}}
    check = {"component": "pair.base", "metric": "mass", "target": 0.006, "tolerance": 1e-12}
    model = build(pair(component_materials=override, checks=[check]))
    total = model.report["total"]
    assert not total["mass_complete"] and total["missing_density"] == ["pair.copy"]
    assert total["mass"] is total["mass_center"] is total["inertia_kg_mm2"] is None
    assert total["center"] == pytest.approx([35, 25, 55])
    assert total["inertia_mm5"] is not None
    assert model.report["components"]["pair.copy"]["mass_center"] is None
    assert model.report["checks"][0]["passed"]
    package(model, tmp_path, formats=[])
    with (tmp_path / "bom.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert rows[1]["material"] == "To select" and rows[1]["mass_kg"] == ""
    for key in (None, "pair.copy"):
        with pytest.raises(ValueError, match="known material density"):
            build(pair(component_materials=override, checks=[{**check, "component": key}]))


def test_bom_material_and_mass_and_serialization(tmp_path):
    plan = pair(component_materials={"pair.copy": {**SECOND, "name": " +Untrusted"}})
    model = build(plan)
    package(model, tmp_path, formats=[])
    with (tmp_path / "bom.csv").open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert [r["material"] for r in rows] == ["Light", "' +Untrusted"]
    assert [float(r["mass_kg"]) for r in rows] == pytest.approx([0.006, 0.018])
    assert Plan.model_validate_json((tmp_path / "plan.json").read_bytes()) == plan
    assert json.loads((tmp_path / "report.json").read_bytes())["total"]["mass_center"] == pytest.approx(
        [45, 22.5, 60]
    )


def test_empty_map_does_not_change_v1_or_legacy_reports():
    legacy = pair(version="1.0", component_materials={})
    current = pair(component_materials={})
    for plan in (legacy, current):
        assert "component_materials" not in plan.model_dump(mode="json")
        assert "component_materials" not in json.loads(plan.model_dump_json())
        assert "component_materials" not in plan.resolved().model_dump(mode="json")
        report = build(plan).report
        assert report["total"]["mass"] == pytest.approx(0.012)
        assert "mass_center" not in report["total"]
        assert "material" not in report["components"]["pair.base"]
    with pytest.raises(ValueError, match="CAD-IR 1.1"):
        pair(version="1.0")


def test_non_solid_is_not_a_zero_mass_component():
    sketch = {
        "id": "outline",
        "op": "sketch",
        "args": {"entities": [{"kind": "circle", "center": [0, 0], "radius": 10}]},
    }
    report = build(pair(features=[sketch], component_materials={"outline": FIRST})).report
    assert report["total"]["non_solid"] == ["outline"]
    assert report["total"]["mass"] is None
    assert report["components"]["outline"]["mass"] is None


def test_unknown_name_and_unsupported_backends():
    with pytest.raises(ValueError, match="unknown output component"):
        build(pair(component_materials={"copy": SECOND}))
    with pytest.raises(ValueError, match="component_materials"):
        _request(pair())
    with pytest.raises(ValueError, match="component_materials"):
        compile_plan(Submit(session="0" * 32, plan=pair().model_dump(mode="json")))


def test_legacy_far_placement_central_inertia():
    plan = pair(version="1.0", component_materials={}, origin=[100_000_000, 0, 0], features=[BOX])
    total = build(plan).report["total"]
    assert total["center"] == pytest.approx([100_000_005, 10, 15], abs=1e-7, rel=0)
    assert "mass_center" not in total
    for row, reference in zip(
        total["inertia_kg_mm2"], [[0.65, 0, 0], [0, 0.5, 0], [0, 0, 0.25]], strict=True
    ):
        assert row == pytest.approx(reference, abs=1e-10)
