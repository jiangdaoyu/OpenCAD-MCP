import base64
import math
from io import BytesIO
from pathlib import Path
from xml.etree import ElementTree
from zipfile import ZipFile

import cadquery as cq
import pytest
from OCP.IFSelect import IFSelect_RetDone
from OCP.IGESControl import IGESControl_Reader
from PIL import Image

from opencad.engine import build
from opencad.ir import Plan, expression
from opencad.manufacture import flat_channel, flat_dxf, package
from opencad.solvers import Study
from opencad.store import Store
from opencad.workflow import create, dispatch, reference, repair, requirements


def plate():
    return Plan.model_validate_json(Path("examples/plate.json").read_text())


def test_export_readback(tmp_path):
    m = build(plate())
    manifest = package(m, tmp_path, width=480)
    assert set(manifest["seconds"]) == set(m.plan.exports)
    volume = m.report["total"]["volume"]
    assert m.report["total"]["mass"] == pytest.approx(volume * 2700e-9)
    assert cq.importers.importStep(str(tmp_path / "model.step")).val().Volume() == pytest.approx(volume)
    assert cq.Shape.importBrep(str(tmp_path / "model.brep")).Volume() == pytest.approx(volume)
    reader = IGESControl_Reader()
    assert reader.ReadFile(str(tmp_path / "model.iges")) == IFSelect_RetDone
    assert reader.TransferRoots() > 0
    with ZipFile(tmp_path / "model.3mf") as z:
        assert any(i.endswith(".model") for i in z.namelist())
    assert (tmp_path / "model.stl").stat().st_size > 1000
    ElementTree.parse(tmp_path / "drawing.svg")
    assert (tmp_path / "section.dxf").stat().st_size > 2000
    assert (tmp_path / "viewer.html").is_file()
    assert not Study(
        physics="static",
        component="plate",
        element_size_m=0.001,
        boundaries={},
        material_properties_si={},
    ).boundaries


def test_unfold(tmp_path):
    vals = dict(width=80, height=40, depth=120, thickness=2, radius=4, k_factor=0.42)
    result = flat_dxf(tmp_path / "u.dxf", vals)
    assert result["blank_width"] == pytest.approx(136 + 4.84 * math.pi)
    with pytest.raises(ValueError):
        flat_channel(**(vals | dict(k_factor=2)))


def test_transaction_history(tmp_path):
    store = Store(tmp_path)
    p = plate()
    a = store.execute("p", p, "r1")
    assert store.execute("p", p, "r1")["replayed"]
    store.move("p", "snapshot", "first")
    p.parameters["length"] = 120.0
    with pytest.raises(ValueError, match="reused"):
        store.execute("p", p, "r1")
    b = store.execute("p", p, "r2", a["id"])
    with pytest.raises(ValueError, match="stale"):
        store.execute("p", p, expected=a["id"])
    p.parameters["length"] = 1.0
    with pytest.raises(ValueError):
        store.execute("p", p)
    assert store.head("p") == b["id"]
    store.move("p", "undo")
    assert store.head("p") == a["id"]
    store.move("p", "restore", revision=b["id"])
    store.move("p", "restore", "first")
    assert store.head("p") == a["id"]
    assert len(store.history("p")["revisions"]) == 2
    with pytest.raises(ValueError):
        store.read("other", a["id"])
    with pytest.raises(ValueError):
        store.head("../a")
    with pytest.raises(ValueError):
        with store.staging() as (folder, final):
            package(build(plate()), folder, ["brep", "../../outside"])
    assert not final.exists() and not list(tmp_path.glob(".stage-*"))


@pytest.mark.parametrize(
    "expr",
    [
        "=__import__('os')",
        "=max(1,2)",
        "=1**2",
        "=x.__class__",
        "=True",
        "=[1]",
        "=1e999",
        "=2/0",
        "=x*1e12",
    ],
)
def test_numeric_expressions(expr):
    with pytest.raises((ValueError, ZeroDivisionError)):
        expression(expr, {"x": 2.0})


def test_dependencies():
    p = plate()
    p.parameters.update(a="=b+4", b="=width/4")
    assert p.resolved().parameters["a"] == 18
    p.parameters["b"] = "=a"
    with pytest.raises(ValueError, match="cyclic"):
        p.resolved()
    with pytest.raises(ValueError):
        Plan.model_validate(p.model_dump() | {"version": "2"})
    with pytest.raises(ValueError):
        Plan(name="p", features=[{"id": "a", "op": "translate", "inputs": ["unknown"]}])


def test_repair(tmp_path):
    p = plate()
    p.features[1].args["radius"] = 96
    p.checks = p.checks[:-1]
    result = dispatch("diagnose", dict(plan=p.model_dump()), root=tmp_path)
    assert result["repairable"] and result["error"]["feature"] == "rounded"
    proposal = repair(p)
    assert proposal["changes"] and proposal["report"]["total"]["valid"]
    assert p.features[1].args["radius"] == 96
    assert not Store(tmp_path).head("mount_plate")


def test_requirements():
    assert requirements("box length40 width20 height8")["parameters"] == dict(
        length=40, width=20, height=8
    )
    req = requirements("法兰 外径 100 内径 20")
    assert req["kind"] == "flange" and req["parameters"] == dict(outer=100, bore=20)
    m = build(Plan.model_validate(create(req["kind"], req["parameters"])))
    assert m.report["total"]["x"] == pytest.approx(100)
    im = BytesIO()
    Image.new("L", (32, 32)).save(im, format="PNG")
    assert reference(
        base64.b64encode(im.getvalue()), 20, [[0, 0], [0, 10]], {"radius": [[1, 1], [4, 5]]}
    )["estimates_mm"] == {"radius": 10}


def test_workflow(tmp_path):
    def call(action, **kw):
        return dispatch(action, dict(project="test", **kw), root=tmp_path)

    p = Plan.model_validate_json(Path("examples/linkage.json").read_text())
    first = call("execute", plan=p.model_dump())
    assert call("features")["tree"]
    call("copy", target="second")
    frames = call("motion", parameter="angle", values=[0.0, 45.0, 90.0])["frames"]
    assert frames[0]["centers"] != frames[-1]["centers"]
    assert not call("interference")["interference"]
    call("rebuild", parameters={"angle": 60.0})
    assert call("compare", other="second")["delta"]["volume"] == pytest.approx(0, abs=1e-8)
    assert call("verify")["overall"]["valid"]
    result = call("export", formats=["viewer"], previous=first["id"])
    assert Path(result["directory"], "viewer.html").is_file()
