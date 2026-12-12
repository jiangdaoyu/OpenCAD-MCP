import csv
import json
from pathlib import Path

import pytest

from opencad.analysis import interference
from opencad.engine import build
from opencad.ir import Material, Plan
from opencad.manufacture import package
from opencad.workflow import requirements, create, dispatch


def joint():
    return Plan.model_validate_json(Path("examples/bolted_mount.json").read_bytes())


@pytest.mark.parametrize(
    "query",
    ["公制连接件 M8×30 夹紧厚度16", "metric joint M8x1.25x30 grip=16", "螺栓连接 M8 x 30 夹持厚度 16"],
)
def test_fastener_natural_input(query):
    result = requirements(query)
    assert result["kind"] == "metric_joint"
    assert result["parameters"] == dict(diameter=8, length=30, grip=16)
    plan = create(result["kind"], result["parameters"])
    assert build(Plan(**plan)).report["hardware"]["joints"]["unit"]["thread"] == "M8x1.25"


@pytest.mark.parametrize(
    "query", ["metric joint M8x30 length 40", "metric joint M8x1x30", "metric joint M8x30 M6x30"]
)
def test_conflict(query):
    with pytest.raises(ValueError):
        requirements(query)


def test_bolted_mount_kit_tracking_and_bom(tmp_path):
    p = joint()
    m = build(p)
    assert len(m.parts) == 10
    assert not interference(m.parts)["interference"]
    manifest = package(m, tmp_path, formats=[])
    assert {"hardware.json", "procurement.csv", "bom.csv"} <= set(manifest["sha256"])
    result = json.loads((tmp_path / "hardware.json").read_text())
    assert set(result["joints"]) == {"fasteners.left", "fasteners.right"}
    with (tmp_path / "procurement.csv").open(encoding="utf8") as f:
        rows = list(csv.DictReader(f))
    assert {row["kind"]: int(row["quantity"]) for row in rows} == {"bolt": 2, "nut": 2, "washer": 4}
    assert {k for row in rows for k in row["components"].split()} == {
        k for k in m.parts if k.startswith("fasteners.")
    }
    assert all(row["material"] == "Steel (nominal)" for row in rows)
    assert m.report["total"]["mass_complete"]
    assert m.report["total"]["mass"] == pytest.approx(0.278841225, abs=1e-8)
    # Two fasteners from the same kit can have different materials.
    p.component_materials["fasteners.left.nut"] = Material(name="=DANGER()", density_kg_m3=7850)
    m = build(p)
    assert len(m.report["hardware"]["items"]) == 4
    package(m, tmp_path / "edited", formats=[])
    rows = (tmp_path / "edited" / "procurement.csv").read_text()
    assert "'=DANGER()" in rows


def test_no_spare_or_modified_hardware_items(tmp_path):
    p = joint()
    p.component_materials = {}
    p.checks = []
    p.outputs = ["plate"]
    assert "hardware" not in build(p).report
    p.outputs = ["left"]
    model = build(p)
    assert set(model.report["hardware"]["joints"]) == {"left"}
    assert sum(row["quantity"] for row in model.report["hardware"]["items"]) == 4
    caps = dispatch("capabilities", {}, root=tmp_path)
    assert caps["fasteners"]["M8"]["pitch"] == 1.25
