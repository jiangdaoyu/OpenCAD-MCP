"""Native arc and revolve contracts. Only the final, explicitly gated test uses real COM."""

import math
import os
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from opencad.ir import Plan
from opencad.native.compile import compile_plan
from opencad.native.protocol import Submit, capabilities
from opencad.native.worker import IDENTITY, Desktop, NativeError


def ring(angle=360):
    # Revolve a semicircular face of radius 3 about +Y. Its centroid radius is 10 + 4/pi.
    return {
        "name": "ArcRing",
        "parameters": {"sweep": angle},
        "features": [
            {
                "id": "section",
                "op": "sketch",
                "args": {
                    "entities": [
                        {"kind": "arc", "start": [10, -3], "mid": [13, 0], "end": [10, 3]},
                        {"kind": "line", "start": [10, 3], "end": [10, -3]},
                    ]
                },
            },
            {
                "id": "ring",
                "op": "revolve",
                "inputs": ["section"],
                "args": {"start": [0, 0, 0], "end": [0, 10, 0], "angle": "=sweep"},
            },
        ],
        "exports": ["step"],
        "checks": [
            {"metric": "y", "target": 6, "tolerance": 0.005},
            {
                "metric": "volume",
                "target": math.radians(abs(angle)) * (10 + 4 / math.pi) * 4.5 * math.pi,
                "tolerance": 0.01,
            },
        ],
    }


def compile_ring(plan, **options):
    return compile_plan(Submit.model_validate({"session": "0" * 32, "plan": plan, "options": options}))


def simulated_revolve(tmp_path, plan, *centers):
    """Simulation only. Never dispatch to a desktop or produce synthetic artifacts."""
    spec = compile_ring(plan)
    (node,) = spec["parts"].values()
    desktop = Desktop(None, spec, tmp_path, SimpleNamespace(null=None), lambda: None)
    doc, plane, sketch = Mock(), Mock(), Mock()
    plane.GetTypeName2.return_value = "RefPlane"
    plane.GetSpecificFeature2.return_value.Transform.ArrayData = IDENTITY
    plane.GetNextFeature.return_value = None
    sketch.GetTypeName2.return_value = "ProfileFeature"
    sketch.GetNextFeature.return_value = None
    sketch.Name = "Section"
    doc.FirstFeature.side_effect = [plane, plane, sketch]
    doc.SketchManager.AddToDB = False
    doc.SketchManager.CreateCenterLine.return_value.ConstructionGeometry = True
    feature = doc.FeatureManager.FeatureRevolve2.return_value
    doc.FeatureByName.return_value = feature
    definition = feature.GetDefinition.return_value
    definition.GetRevolutionAngle.return_value = math.radians(abs(node["angle"]))
    definition.ReverseDirection = node["angle"] < 0
    face = Mock()
    feature.GetFaces.return_value = [face]
    face.GetBody.return_value.GetMassProperties.side_effect = [[0.0, 0.0, z] for z in centers]
    return desktop, doc, node


@pytest.mark.parametrize("angle", [360, -360, 90, -90, 270, -270])
def test_arc_revolve_contract_against_occt(angle, tmp_path):
    from opencad.engine import build

    plan = ring(angle)
    expected = build(Plan.model_validate(plan)).report["total"]
    assert expected["volume"] == pytest.approx(plan["checks"][1]["target"], abs=0.00001)
    desktop, doc, node = simulated_revolve(tmp_path, plan, expected["center"][2] / 1000)
    desktop.build(doc, node)
    manager = doc.SketchManager
    manager.CreateArc.assert_called_once_with(0.01, 0, 0, 0.01, -0.003, 0, 0.01, 0.003, 0, 1)
    manager.CreateCenterLine.assert_called_once_with(0, 0, 0, 0, 0.01, 0)
    data = doc.SelectionManager.CreateSelectData.return_value
    assert data.Mark == 16 and manager.AddToDB is False
    manager.CreateCenterLine.return_value.Select4.assert_called_once_with(True, data)
    doc.FeatureManager.FeatureRevolve2.assert_called_once_with(
        True,
        True,
        False,
        False,
        angle < 0,
        False,
        0,
        0,
        math.radians(abs(angle)),
        0.0,
        False,
        False,
        0.0,
        0.0,
        0,
        0.0,
        0.0,
        False,
        True,
        True,
    )
    feature = doc.FeatureManager.FeatureRevolve2.return_value
    feature.ModifyDefinition.assert_not_called()
    assert desktop.tree == [
        {"source": "ring", "native": "oc_0_ring", "operation": "revolve", "edits": []}
    ]
    assert "revolve" in capabilities()["operations"]


def test_axis_datum_and_nested_placement(tmp_path):
    plan = ring()
    del plan["features"][1]["args"]["angle"]
    plan["origin"] = [1, 2, 3]
    plan["datums"] = {"datum": [2, 4, 1]}
    plan["features"][0]["args"]["datum"] = "datum"
    plan["features"][1]["args"].update(start=[5, 10, 1], end=[5, 0, 1])
    plan["features"].append(
        {"op": "translate", "id": "copy", "inputs": ["ring"], "args": {"offset": [-2, 4, -4]}}
    )
    desktop, doc, node = simulated_revolve(tmp_path, plan)
    assert node["side"] == 1 and node["angle"] == 360
    desktop.build(doc, node)
    doc.SketchManager.CreateArc.assert_called_once_with(
        0.011, 0.010, 0, 0.011, 0.007, 0, 0.011, 0.013, 0, 1
    )
    doc.SketchManager.CreateCenterLine.assert_called_once_with(0.004, 0.016, 0, 0.004, 0.006, 0)


@pytest.mark.parametrize(("mid", "direction"), [([10, 3], 1), ([11.8, -2.4], -1)])
def test_extruded_arc_preserves_major_minor_choice(mid, direction):
    from opencad.engine import build

    plan = ring()
    plan["checks"] = []
    plan["features"][0]["args"]["entities"] = [
        {"kind": "arc", "start": [13, 0], "mid": mid, "end": [10, -3]},
        {"kind": "line", "start": [10, -3], "end": [13, 0]},
    ]
    plan["features"][1].update(op="extrude", args={"height": 5})
    if direction == -1:
        with pytest.raises(ValueError, match="negative arc loop"):
            compile_ring(plan)
        plan["features"][1]["args"]["direction"] = [0, 0, 1]
    arc = compile_ring(plan)["parts"]["ring"]["profile"][0]
    manager = Mock()
    Desktop.entity(manager, arc, 5, 7)
    assert manager.CreateArc.call_args.args == pytest.approx(
        (0.015, 0.007, 0, 0.018, 0.007, 0, 0.015, 0.004, 0, direction)
    )
    minor_area = 9 * (math.pi / 4 - 0.5)
    expected_area = 9 * math.pi - minor_area if direction == 1 else minor_area
    metrics = build(Plan.model_validate(plan)).report["total"]
    assert metrics["volume"] == pytest.approx(5 * expected_area)
    assert metrics["center"][2] == pytest.approx(2.5)
    plan["features"][1]["args"]["direction"] = [0, 0, -1]
    with pytest.raises(ValueError, match="only accepts direction"):
        compile_ring(plan)


@pytest.mark.parametrize(
    "args",
    [
        {"angle": 0},
        {"angle": 361},
        {"angle": -361},
        {"end": [0, 0, 0]},
        {"end": [0, 1, 1]},
        {"start": [1, 2]},
        {"start": [0, 0, 1]},
        {"start": [0, 0, 0], "end": [10, 0, 0]},
        {"method": "FeatureRevolve2"},
    ],
)
def test_invalid_revolve_preflight(args):
    plan = ring()
    plan["features"][1]["args"].update(args)
    with pytest.raises(ValueError):
        compile_ring(plan)


def test_reject_unsupported_revolve_inputs():
    for mode in ("surface", "sheet_base", "weldment"):
        with pytest.raises(ValueError, match="solid"):
            compile_ring({**ring(), "checks": []}, feature=mode)
    with pytest.raises(ValueError, match="Z=0"):
        compile_ring({**ring(), "origin": [0, 0, 1]})
    plan = ring()
    plan["features"][0].update(op="box", args={"length": 1, "width": 1, "height": 1})
    with pytest.raises(ValueError, match="requires an XY sketch"):
        compile_ring(plan)
    plan = ring()
    plan["features"][0]["args"]["entities"].pop()
    with pytest.raises(ValueError, match="closed"):
        compile_ring(plan)


@pytest.mark.parametrize("mid", [[10, -3], [10, 0], [10, 3], [10.000000001, 0]])
def test_reject_degenerate_arcs(mid):
    plan = ring()
    plan["features"][0]["args"]["entities"][0]["mid"] = mid
    with pytest.raises(ValueError, match="Native arc"):
        compile_ring(plan)


@pytest.mark.parametrize(
    "entities",
    [
        [{"kind": "circle", "center": [2, 0], "radius": 3}],
        [{"kind": "ellipse", "center": [2, 0], "rx": 3, "ry": 1}],
        [{"kind": "rectangle", "origin": [-1, 0], "width": 2, "height": 3}],
        [{"kind": "polygon", "points": [[-1, 0], [2, 0], [2, 3]]}],
        # x = 0 is crossed at an interior extremum, despite start/mid/end all x > 0.
        [
            {"kind": "arc", "start": [2, -3], "mid": [0.2, -2.4], "end": [2, 3]},
            {"kind": "line", "start": [2, 3], "end": [2, -3]},
        ],
    ],
)
def test_reject_axis_crossing(entities):
    plan = ring()
    plan["features"][0]["args"]["entities"] = entities
    with pytest.raises(ValueError, match="cross the axis"):
        compile_ring(plan)


def test_partial_revolve_reverses_then_rechecks(tmp_path):
    desktop, doc, node = simulated_revolve(tmp_path, ring(90), 0.007, -0.007)
    desktop.build(doc, node)
    feature = doc.FeatureManager.FeatureRevolve2.return_value
    definition = feature.GetDefinition.return_value
    assert definition.ReverseDirection is True
    feature.ModifyDefinition.assert_called_once_with(definition, doc, None)
    doc.ForceRebuild3.assert_called_once_with(False)
    doc.FeatureByName.assert_called_once_with("oc_0_ring")


@pytest.mark.parametrize("failure", ["axis", "selection", "arc", "direction", "angle", "sense"])
def test_revolve_failure_never_saves(failure, tmp_path):
    desktop, doc, node = simulated_revolve(tmp_path, ring(90), 0 if failure == "sense" else 0.007, 0.007)
    axis = doc.SketchManager.CreateCenterLine.return_value
    if failure == "axis":
        axis.ConstructionGeometry = False
    if failure == "selection":
        axis.Select4.return_value = False
    if failure == "arc":
        doc.SketchManager.CreateArc.return_value = None
    if failure == "angle":
        feature = doc.FeatureManager.FeatureRevolve2.return_value
        feature.GetDefinition.return_value.GetRevolutionAngle.return_value = 0.1
        feature.GetFaces.return_value[0].GetBody.return_value.GetMassProperties.side_effect = [
            [0, 0, -0.007]
        ]
    with pytest.raises(
        NativeError, match={"direction": "direction mismatch", "angle": "angle mismatch"}.get(failure)
    ):
        desktop.build(doc, node)
    assert doc.SketchManager.AddToDB is False
    doc.Extension.SaveAs.assert_not_called()


@pytest.mark.skipif(
    sys.platform != "win32"
    or os.getenv("OPENCAD_TEST_SOLIDWORKS") != "1"
    or os.getenv("OPENCAD_TEST_SW_REVOLVE") != "1",
    reason="Requires a dedicated licensed Windows desktop and explicit revolve test authorization",
)
@pytest.mark.parametrize("angle", [360, 90, -90])
def test_live_revolve_step_and_direction(angle, tmp_path):
    import cadquery as cq
    from opencad.engine import build
    from opencad.native.service import execute, file_manifest

    plan = ring(angle)
    expected = build(Plan.model_validate(plan)).report["total"]
    state, result = execute(compile_ring(plan), tmp_path, threading.Event(), 180)
    assert state == "done", result
    files = file_manifest(tmp_path, result["files"])
    assert set(files) == {"part0.step", "part0.SLDPRT"}
    assert all(c["passed"] for c in result["checks"])
    assert result["features"][0]["operation"] == "revolve"
    native = result["measurements"]["ring"]
    step = cq.importers.importStep(str(tmp_path / "part0.step")).val()
    assert step.isValid() and len(step.Solids()) == 1
    for volume in (native["volume"], step.Volume()):
        assert volume == pytest.approx(expected["volume"], abs=0.01)
    for center in (native["center"], step.Center().toTuple()):
        assert center == pytest.approx(expected["center"], abs=0.005)
    print({"revision": result["revision"], "checks": result["checks"], "files": files})
