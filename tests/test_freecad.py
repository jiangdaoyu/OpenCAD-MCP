"""Translation and process contract checks. No simulated test counts as FreeCAD execution."""

import json
import math
import subprocess
import sys
from pathlib import Path
from zipfile import ZipFile

import pytest

from opencad import freecad
from opencad.ir import Plan


def part() -> Plan:
    return Plan.model_validate(
        {
            "name": "mount",
            "parameters": {"radius": "=diameter/2", "diameter": 4, "height": 8},
            "features": [
                {"id": "stock", "op": "box", "args": {"length": 20, "width": 20, "height": "=height"}},
                {"id": "tool", "op": "cylinder", "args": {"radius": "=radius", "height": "=height+2"}},
                {
                    "id": "centered",
                    "op": "translate",
                    "inputs": ["tool"],
                    "args": {"offset": [10, 10, -1]},
                },
                {"id": "mount", "op": "cut", "inputs": ["stock", "centered"]},
            ],
        }
    )


def test_translation_produces_spreadsheet_links_and_booleans():
    job = freecad._request(part())
    assert job["rows"] == [["diameter", "4.0"], ["height", "8.0"], ["radius", "=(B1 / 2.0)"]]
    assert job["objects"][0]["dimensions"]["Height"] == "(Parameters.B2) * 1 mm"
    assert job["objects"][1]["dimensions"]["Radius"] == "(Parameters.B3) * 1 mm"
    assert job["objects"][2]["dimensions"]["Placement.Base.z"] == -1
    assert job["objects"][3]["kind"] == "Part::Cut"
    assert job["objects"][3]["inputs"] == ["stock", "centered"]
    assert job["outputs"] == ["mount"]


def test_refuse_unsupported_or_non_arithmetic_before_worker(tmp_path):
    plan = part()
    plan.features[0].op = "fillet"
    with pytest.raises(ValueError, match="Unsupported FCStd"):
        freecad.export_fcstd(plan, tmp_path / "shape.FCStd")
    plan = part()
    plan.parameters["diameter"] = "=print(1)"
    with pytest.raises(ValueError):
        freecad.export_fcstd(plan, tmp_path / "shape.FCStd")
    plan = part()
    plan.origin = (0, 5, 0)
    with pytest.raises(ValueError, match="origin"):
        freecad.export_fcstd(plan, tmp_path / "shape.FCStd")


def test_discovery_rejects_relative_binary(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENCAD_FREECAD_CMD", "untrusted.exe")
    assert not freecad.available()
    with pytest.raises(RuntimeError, match="unavailable"):
        freecad.export_fcstd(part(), tmp_path / "shape.FCStd")


def test_protocol_and_atomic_publish_simulation(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENCAD_FREECAD_CMD", sys.executable)
    monkeypatch.setenv("PRIVATE_TEST_TOKEN", "must-not-forward")
    path = tmp_path / "part.FCStd"
    path.write_bytes(b"before")
    result = []

    def simulate(args, **opts):
        working = opts["cwd"]
        assert opts["shell"] is False and opts["timeout"] == 90
        assert opts["env"]["HOME"] == str(working)
        assert "PRIVATE_TEST_TOKEN" not in opts["env"]
        assert len(args) == 2 and Path(args[1]).read_text(encoding="utf-8") == freecad._WORKER
        assert json.loads((working / "job.json").read_text()) == freecad._request(part())
        if result:
            (working / "verified.json").write_text(json.dumps(result))
            with ZipFile(working / "result.FCStd", "w") as archive:
                archive.writestr("Document.xml", "simulated")

    monkeypatch.setattr(subprocess, "run", simulate)
    with pytest.raises(RuntimeError, match="verify"):
        freecad.export_fcstd(part(), path)
    assert path.read_bytes() == b"before"
    result.append(10)
    with pytest.raises(ValueError, match="volume"):
        freecad.export_fcstd(part(), path)
    assert path.read_bytes() == b"before"
    result[0] = (20 * 20 - math.pi * 2**2) * 8
    freecad.export_fcstd(part(), path)
    assert list(tmp_path.iterdir()) == [path]
    with ZipFile(path) as archive:
        assert archive.read("Document.xml") == b"simulated"


@pytest.mark.skipif(not freecad.available(), reason="Actual FreeCADCmd executable required")
def test_actual_freecad_round_trip(tmp_path):
    for diameter in (4, 8):
        plan = part()
        plan.parameters["diameter"] = float(diameter)
        path = tmp_path / f"mount_{diameter}.FCStd"
        freecad.export_fcstd(plan, path)
        with ZipFile(path) as archive:
            xml = archive.read("Document.xml")
            for kind in (
                b"Spreadsheet::Sheet",
                b"Part::Box",
                b"Part::Cylinder",
                b"Part::Compound",
                b"Part::Cut",
            ):
                assert kind in xml
            assert b"Parameters.B" in xml


@pytest.mark.skipif(not freecad.available(), reason="Actual FreeCADCmd executable required")
def test_change_native_parameter_and_reopen(tmp_path, monkeypatch):
    """Change one input inside the saved document without replaying CAD-IR."""
    freecad.export_fcstd(part(), tmp_path / "original.FCStd")
    script = r"""
import json
from pathlib import Path
import FreeCAD as App
import Part
import Spreadsheet

here=Path(__file__).resolve().parent
doc=App.openDocument(str(here/"original.FCStd"))
doc.Parameters.set("B1","10")
doc.recompute()
doc.saveAs(str(here/"edited.FCStd"))
App.closeDocument(doc.Name)
doc=App.openDocument(str(here/"edited.FCStd"))
doc.recompute()
body=doc.Operation004.Shape
evidence=dict(valid=body.isValid(),volume=body.Volume,radius=doc.Operation002.Radius.Value,version=list(App.Version())[:3])
(here/"measure.json").write_text(json.dumps(evidence))
App.closeDocument(doc.Name)
"""
    monkeypatch.setattr(freecad, "_WORKER", script)
    freecad._run(freecad._command(), tmp_path, {})
    result = json.loads((tmp_path / "measure.json").read_text())
    assert result["valid"] and result["radius"] == pytest.approx(5)
    assert result["volume"] == pytest.approx((400 - 25 * math.pi) * 8, abs=1e-6)


@pytest.mark.skipif(not freecad.available(), reason="Actual FreeCADCmd executable required")
def test_freecad_compound_solid_features(tmp_path):
    plan = Plan(
        name="boolean_set",
        features=[
            dict(id="stock", op="box", args=dict(length=8, width=8, height=8)),
            dict(id="round", op="sphere", args=dict(radius=5)),
            dict(id="middle", op="intersect", inputs=["stock", "round"]),
            dict(id="taper", op="cone", args=dict(r1=4, r2=1, height=6)),
            dict(id="joined", op="fuse", inputs=["middle", "taper"]),
            dict(id="extra", op="translate", inputs=["round"], args=dict(offset=[20, 0, 0])),
            dict(id="pair", op="assembly", inputs=["joined", "extra"]),
        ],
    )
    freecad.export_fcstd(plan, tmp_path / "pair.FCStd")
    assert (tmp_path / "pair.FCStd").stat().st_size > 0
