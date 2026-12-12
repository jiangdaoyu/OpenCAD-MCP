"""Inspection rows represent checked, placed B-Reps and retain the originating CAD-IR."""

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import get_args

import pytest
from OCP.BRep import BRep_Tool
from OCP.TopLoc import TopLoc_Location

from opencad.analysis import inspect_parts
from opencad.engine import build
from opencad.inspection import UNITS, write_inspection
from opencad.ir import Check, Plan
from opencad.manufacture import package


def pin(**changes):
    top = {"normal": [0, 0, 1]}
    return Plan.model_validate(
        {
            "name": "Pin",
            "parameters": {"r": 3, "h": 10},
            "material": {"name": "Al", "density_kg_m3": 2700},
            "features": [
                {"id": "pin", "op": "cylinder", "args": {"radius": "=r", "height": "=h"}},
                {"id": "group", "op": "assembly", "inputs": ["pin"]},
            ],
            "checks": [
                dict(metric="x", target=6.25, tolerance=0.25),
                dict(metric="y", target=5.875, tolerance=0.25),
                dict(metric="z", target="=h", tolerance=0),
                dict(metric="area", target=78 * math.pi, tolerance=1e-8),
                dict(metric="volume", target=90 * math.pi, tolerance=1e-8),
                dict(metric="mass", target=90 * math.pi * 2700e-9, tolerance=1e-12),
                dict(
                    metric="diameter",
                    target="=r*2",
                    component="group.pin",
                    selector={"geometry": "CYLINDER", "near": ["=r", 0, "=h/2"]},
                    tolerance=0,
                ),
                dict(metric="face_area", selector=top, target=9 * math.pi, tolerance=1e-9),
                dict(
                    metric="edge_length",
                    selector={"geometry": "CIRCLE", "extreme": "+z"},
                    target=6 * math.pi,
                    tolerance=1e-9,
                ),
                dict(
                    metric="face_distance",
                    selector=top,
                    second={"normal": [0, 0, -1]},
                    target="=h",
                    tolerance=1e-9,
                ),
                dict(metric="wall_chord", selector=top, target="=h", tolerance=1e-9),
            ],
            **changes,
        }
    )


def table(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_units_limits_selectors_and_round_trip(tmp_path):
    path = tmp_path / "inspection.csv"
    model = build(pin())
    write_inspection(model, path)
    rows = table(path)
    assert {row["metric"] for row in rows} == set(get_args(Check.model_fields["metric"].annotation))
    assert [row["unit"] for row in rows] == [
        "mm",
        "mm",
        "mm",
        "mm²",
        "mm³",
        "kg",
        "mm",
        "mm²",
        "mm",
        "mm",
        "mm",
    ]
    for i, (row, result) in enumerate(zip(rows, model.report["checks"], strict=True)):
        assert row["model"] == "Pin" and int(row["check_index"]) == i
        assert row["metric"] == result["metric"] and row["unit"] == UNITS[row["metric"]]
        assert row["status"] == "PASS"
        for key in ("target", "measured", "tolerance", "error"):
            assert float(row[key]) == result[key]
        assert json.loads(row["source_check"]) == model.plan.checks[i].model_dump(exclude_none=True)
        for key in ("selector", "second"):
            assert (json.loads(row[key]) if row[key] else None) == result[key]
    assert rows[0]["scope"] == "total" and rows[0]["component"] == ""
    assert float(rows[0]["deviation"]) == -0.25
    assert float(rows[1]["deviation"]) == 0.125
    assert [float(rows[0][k]) for k in ("lower_limit", "upper_limit")] == [6, 6.5]
    diameter = rows[6]
    assert diameter["scope"] == "component" and diameter["component"] == "group.pin"
    assert json.loads(diameter["selector"])["near"] == [3, 0, 5]
    assert json.loads(diameter["source_check"])["target"] == "=r*2"
    assert json.loads(rows[9]["second"])["normal"] == [0, 0, -1]


def test_repeated_metrics_and_diagnostic_failure(tmp_path):
    plan = pin(checks=[dict(metric="x", target=v, tolerance=0) for v in [6, 7, 6]])
    with pytest.raises(ValueError, match="acceptance failed"):
        build(plan)
    path = tmp_path / "inspection.csv"
    write_inspection(build(plan, accept=False), path)
    rows = table(path)
    assert [row["status"] for row in rows] == ["PASS", "FAIL", "PASS"]
    assert float(rows[1]["deviation"]) == -1 and float(rows[1]["error"]) == 1
    with pytest.raises(FileExistsError):
        write_inspection(build(pin()), path)
    assert table(path) == rows


@pytest.mark.parametrize("change", ["checks", "shape", "parameters", "measured", "missing"])
def test_stale_or_empty_checks_leave_no_inspection_file(tmp_path, change):
    model = build(pin())
    if change == "checks":
        model.plan.checks[0].tolerance = 5
    elif change == "shape":
        model.parts["group.pin"] = model.parts["group.pin"].scale(2)
    elif change == "parameters":
        model.plan.parameters["h"] = 11.0
    elif change == "measured":
        model.report["checks"][0]["measured"] = math.inf
    else:
        model = build(pin(checks=[]))
    path = tmp_path / "inspection.csv"
    with pytest.raises(ValueError, match="inspection"):
        write_inspection(model, path)
    assert not path.exists()


def test_untrusted_label_and_embedded_expression_are_text(tmp_path):
    # Model objects can be constructed in Python with externally supplied keys.
    name = '  +SUM(1,2)\n"extra"'
    model = build(pin(checks=[dict(component="group.pin", metric="z", target="=h", tolerance=0)]))
    for items in (model.parts, model.report["components"]):
        items[name] = items.pop("group.pin")
    model.plan.checks[0].component = model.report["checks"][0]["component"] = name
    path = tmp_path / "inspection.csv"
    write_inspection(model, path)
    (row,) = table(path)
    assert row["component"] == "'" + name
    assert row["source_check"].startswith("{")
    assert json.loads(row["source_check"])["component"] == name
    assert all(not text.lstrip().startswith(("=", "+", "-", "@")) for text in row.values())


def test_opt_in_format_and_manifest(tmp_path):
    default = package(build(pin()), tmp_path / "default", formats=[])
    assert "inspection.csv" not in default["sha256"]
    model = build(pin(exports=["inspection"]))
    for folder, formats in (("plan", None), ("override", ["inspection", "inspection"])):
        manifest = package(model, tmp_path / folder, formats=formats)
        path = tmp_path / folder / "inspection.csv"
        assert manifest["sha256"]["inspection.csv"] == hashlib.sha256(path.read_bytes()).hexdigest()
        assert len(table(path)) == len(model.plan.checks)


def _mount_plate():
    plan = Plan.model_validate_json((Path(__file__).parents[1] / "examples/plate.json").read_bytes())
    for check in plan.checks[:3]:
        check.tolerance = 1e-6
    return build(plan)


def _triangulations(shape):
    return [
        BRep_Tool.Triangulation_s(face.wrapped, TopLoc_Location()) is not None for face in shape.Faces()
    ]


@pytest.mark.parametrize("fmt", ["stl", "3mf"])
def test_mesh_export_does_not_mutate_checked_brep(tmp_path, fmt):
    model = _mount_plate()
    (shape,) = model.parts.values()
    before = _triangulations(shape)
    package(model, tmp_path, [fmt, "inspection", "brep"])
    assert _triangulations(shape) == before
    assert (tmp_path / ("model." + fmt)).stat().st_size > 0
    rows = table(tmp_path / "inspection.csv")
    assert [float(row["measured"]) for row in rows[:3]] == [96, 56, 8]
    assert all(row["status"] == "PASS" for row in rows)


def test_measurements_ignore_existing_mesh_deflection(tmp_path):
    model = _mount_plate()
    (shape,) = model.parts.values()
    shape.tessellate(0.02, 0.1)
    assert any(_triangulations(shape))
    observed = inspect_parts(model.parts, model.plan.resolved())
    assert observed["total"]["bounds"] == model.report["total"]["bounds"]
    assert observed["checks"] == model.report["checks"]
    write_inspection(model, tmp_path / "inspection.csv")
