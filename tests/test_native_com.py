"""Offline COM contract fakes. Fake artifacts never count as live acceptance."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from opencad.native.compile import compile_plan, verify
from opencad.native.protocol import Submit
from opencad.native.worker import IDENTITY, Desktop, NativeError, measure

BLOCK = {"id": "stock", "op": "box", "args": {"length": "=L", "width": 20, "height": 8}}
PLAN = {
    "name": "Test",
    "parameters": {"L": "=W*2", "W": 20},
    "features": [BLOCK],
    "material": {"density_kg_m3": 7800},
    "exports": ["step"],
    "checks": [
        {"metric": "volume", "target": 6400, "tolerance": 0.001},
        {"metric": "mass", "target": 0.04992, "tolerance": 1e-7},
    ],
}


def compile_mock(plan, **options):
    return compile_plan(Submit.model_validate({"session": "f" * 32, "plan": plan, "options": options}))


def test_native_translation_and_metrics():
    sketch = {
        "id": "profile",
        "op": "sketch",
        "args": {"plane": "XY", "entities": [{"kind": "circle", "center": [0, 0], "radius": "=W/5"}]},
    }
    extrude = {"id": "boss", "op": "extrude", "inputs": ["profile"], "args": {"height": 10}}
    translate = {"id": "hole", "op": "translate", "inputs": ["boss"], "args": {"offset": [10, 10, -1]}}
    cut = {"id": "part", "op": "cut", "inputs": ["stock", "hole"]}
    spec = compile_mock(
        {**PLAN, "origin": [1.0, 0.0, 0.0], "features": [BLOCK, sketch, extrude, translate, cut]}
    )
    left, right = spec["parts"]["part"]["children"]
    assert left["profile"][0]["width"] == 40
    assert right["profile"][0]["radius"] == 4
    assert right["offset"] == [11, 10, -1]
    assert spec["parameters"]["L"] == 40
    spec["checks"] = [
        {"component": None, "metric": "x", "target": 60, "tolerance": 0.1},
        {"component": "first", "metric": "volume", "target": 125, "tolerance": 0.01},
    ]
    one = {"min": [0, 0, 0], "max": [5, 5, 5], "volume": 125}
    two = {**one, "min": [55, 0, 0], "max": [60, 5, 5]}
    assert all(item["passed"] for item in verify(spec, {"first": one, "second": two}))


@pytest.mark.parametrize(
    "changes",
    [
        {"features": [{**BLOCK, "op": "sphere"}]},
        {"features": [{**BLOCK, "args": {**BLOCK["args"], "typo": 1}}]},
        {"exports": ["brep"]},
        {"manufacturing": {"flat_pattern": True}},
        {"joints": [{"child": "stock", "kind": "prismatic"}]},
        {"checks": [{"component": "id", "metric": "x", "target": 1, "tolerance": 0}]},
        {
            "features": [
                BLOCK,
                {"id": "bad", "op": "extrude", "inputs": ["stock"], "args": {"height": 5}},
            ]
        },
        {"features": [BLOCK, {"id": "unused", "op": "cylinder", "args": {"height": 2, "radius": 1}}]},
    ],
)
def test_no_silent_downgrade(changes):
    with pytest.raises(ValueError):
        compile_mock({**PLAN, **changes})


def test_reject_exponential_expansion():
    nodes = [BLOCK]
    for i in range(12):
        nodes.append({"id": f"z{i}", "op": "fuse", "inputs": [nodes[-1]["id"]] * 2})
    with pytest.raises(ValueError, match="expansion"):
        compile_mock({**PLAN, "features": nodes})


class Types:
    null = None

    @staticmethod
    def out(kind, initial):
        return SimpleNamespace(value=initial)

    @staticmethod
    def array(kind, values):
        return values


def simulated_box():
    # Metres and kilograms, as with IBody2.
    body = Mock()
    body.Name = "Block"

    def extreme(x, y, z, a, b, c):
        for sign, target, extent in zip((x, y, z), (a, b, c), (0.04, 0.02, 0.008)):
            target.value = extent if sign == 1 else 0
        return True

    body.GetExtremePoint.side_effect = extreme
    body.GetMassProperties.side_effect = lambda density: [
        0.02,
        0.01,
        0.004,
        6.4e-6,
        0.00256,
        6.4e-6 * density,
    ]
    return body


def fake_desktop(tmp_path, monkeypatch, **options):
    for kind, extension in (("PART", "prtdot"), ("ASSEMBLY", "asmdot"), ("DRAWING", "drwdot")):
        template = tmp_path / f"mock.{extension}"
        template.touch()
        monkeypatch.setenv(f"OPENCAD_{kind}_TEMPLATE", str(template))
    sw = Mock()
    doc = Mock()
    sw.GetDocumentCount.return_value = 0
    sw.RevisionNumber.return_value = "offline"
    sw.NewDocument.return_value = doc
    sw.OpenDoc6.return_value = doc
    sw.ActiveDoc = doc
    doc.GetTitle.return_value = "MOCK"
    body = simulated_box()
    doc.GetBodies2.side_effect = [None, None, [body]]
    plane = Mock()
    plane.GetTypeName2.return_value = "RefPlane"
    plane.GetSpecificFeature2.return_value.Transform.ArrayData = IDENTITY
    plane.GetNextFeature.return_value = None
    sketch = Mock()
    sketch.GetTypeName2.return_value = "ProfileFeature"
    sketch.GetNextFeature.return_value = None
    sketch.Name = "Profile"
    doc.FirstFeature.side_effect = [plane, plane, sketch]
    doc.SketchManager.AddToDB = False
    face = Mock()
    face.GetBody.return_value = body
    feature = Mock()
    feature.GetFaces.return_value = [face]
    for method in ["FeatureExtrusion3", "InsertSheetMetalBaseFlange2", "InsertCombineFeature"]:
        getattr(doc.FeatureManager, method).return_value = feature
    doc.GetEquationMgr.return_value.Add2.return_value = 0
    doc.GetComponents.return_value = None
    doc.AddComponent5.return_value.Transform2.ArrayData = IDENTITY
    sw.GetMathUtility.return_value.CreateTransform.return_value.ArrayData = IDENTITY

    def save(path, *args):
        Path(path).write_bytes(b"mock")
        return True

    doc.Extension.SaveAs.side_effect = save
    doc.SaveBMP.side_effect = save
    return Desktop(sw, compile_mock(PLAN, **options), tmp_path, Types(), lambda: None), doc


def test_desktop_contract(tmp_path, monkeypatch):
    driver, doc = fake_desktop(
        tmp_path,
        monkeypatch,
        configuration="Blue",
        rgb=[0, 0.1, 0.8],
        formats=["sldprt", "sldasm", "slddrw", "bmp", "step"],
    )
    driver.spec["material"]["name"] = "Alloy"
    doc.GetMaterialPropertyName2.return_value = "Alloy"
    state, result = driver.run()
    assert state == "done"
    assert result["revision"] == "offline"
    assert all(check["passed"] for check in result["checks"])
    assert set(result["files"]) == {
        "part0.SLDPRT",
        "part0.step",
        "assembly.SLDASM",
        "drawing.SLDDRW",
        "view.bmp",
    }
    assert driver.sw.CloseDoc.call_count == 4
    assert driver.sw.OpenDoc6.call_args.args[0] == str(tmp_path / "part0.SLDPRT")
    doc.SketchManager.CreateCornerRectangle.assert_called_once_with(0.0, 0.0, 0.0, 0.04, 0.02, 0.0)
    assert doc.FeatureManager.FeatureExtrusion3.call_args.args[5] == 0.008
    assert doc.SketchManager.AddToDB is False
    assert doc.GetEquationMgr.return_value.Add2.call_count == 2
    doc.SetMaterialPropertyName2.assert_called_once_with("Blue", "", "Alloy")
    doc.ShowConfiguration2.assert_called_once_with("Blue")
    doc.ShowNamedView2.assert_called_once_with("", 7)
    doc.Create3rdAngleViews2.assert_called_once_with(str(tmp_path / "assembly.SLDASM"))
    assert not driver.created


@pytest.mark.parametrize("mode", ["sheet_base", "weldment", "surface"])
def test_opt_in_conversions(mode, tmp_path, monkeypatch):
    driver, doc = fake_desktop(tmp_path, monkeypatch)
    driver.options["feature"] = mode
    if mode == "surface":
        driver.spec["checks"] = []
        body = simulated_box()
        doc.GetBodies2.side_effect = [None, None, [body], [body]]
    state, result = driver.run()
    assert state == "done"
    if mode == "surface":
        assert result["measurements"]["stock"]["volume"] is None
        doc.FeatureManager.FeatureExtruRefSurface3.assert_called_once()
    if mode == "sheet_base":
        assert doc.FeatureManager.InsertSheetMetalBaseFlange2.call_args.args[0] == 0.008
    if mode == "weldment":
        doc.FeatureManager.InsertWeldmentFeature.assert_called_once()


def test_refuse_other_documents_and_cleanup(tmp_path, monkeypatch):
    driver, doc = fake_desktop(tmp_path, monkeypatch)
    driver.sw.GetDocumentCount.return_value = 1
    with pytest.raises(NativeError, match="dedicated"):
        driver.run()
    driver.sw.CloseDoc.assert_not_called()
    driver.sw.GetDocumentCount.return_value = 0
    doc.FeatureManager.FeatureExtrusion3.return_value = None
    with pytest.raises(NativeError, match="extrude"):
        driver.run()
    driver.sw.CloseDoc.assert_called_once_with("MOCK")


def test_checked_geometry_failure(tmp_path, monkeypatch):
    driver, _doc = fake_desktop(tmp_path, monkeypatch)
    driver.spec["checks"][0]["target"] = 75
    state, result = driver.run()
    assert state == "failed" and not result["checks"][0]["passed"]
    assert "files" not in result
    body = simulated_box()
    body.GetExtremePoint.side_effect = None
    body.GetExtremePoint.return_value = False
    with pytest.raises(NativeError, match="extent"):
        measure(body, Types(), 1000)


def test_sketch_and_fixed_assembly_contract():
    sketch = {
        "id": "profile",
        "op": "sketch",
        "args": {
            "datum": "base",
            "entities": [
                {"kind": "polygon", "points": [[0, 0], [24, 0], [24, 18], [0, 18]]},
                {"kind": "ellipse", "center": [10, 8], "rx": 2, "ry": 4},
                {"kind": "circle", "center": [18, 10], "radius": 1},
            ],
        },
    }
    extrude = {"id": "boss", "op": "extrude", "inputs": ["profile"], "args": {"height": 2}}
    instance = {"id": "copy", "op": "instance", "inputs": ["boss"], "args": {"offset": [30, 0, 0]}}
    body = {"id": "pair", "op": "assembly", "inputs": ["boss", "copy"]}
    plan = {
        "name": "SketchPair",
        "datums": {"base": [1, 2, -1]},
        "features": [sketch, extrude, instance, body],
        "checks": [{"component": "pair.boss", "metric": "z", "target": 2, "tolerance": 0.01}],
    }
    spec = compile_mock(plan, formats=["sldasm"])
    part = spec["parts"]["pair.copy"]
    assert part["offset"] == [31.0, 2.0, -1.0]
    manager = Mock()
    for entity in part["profile"]:
        Desktop.entity(manager, entity, *part["offset"][:2])
    assert manager.CreateLine.call_count == 4
    manager.CreateCircleByRadius.assert_called_once_with(0.049, 0.012, 0.0, 0.001)
    manager.CreateEllipse.assert_called_once_with(0.041, 0.01, 0.0, 0.041, 0.014, 0.0, 0.043, 0.01, 0.0)


@pytest.mark.parametrize(("op", "code"), [("cut", 15902), ("fuse", 15903), ("intersect", 15901)])
def test_multibody_combine_contract(op, code, tmp_path, monkeypatch):
    driver, doc = fake_desktop(tmp_path, monkeypatch)
    node = driver.spec["parts"]["stock"]
    left, right = Mock(), Mock()
    monkeypatch.setattr(driver, "extrude", Mock(side_effect=[left, right]))
    driver.build(doc, {"op": op, "id": "result", "children": [node, node]})
    doc.FeatureManager.InsertCombineFeature.assert_called_once_with(
        code, left if op == "cut" else None, [right] if op == "cut" else [left, right]
    )


def test_native_rejects_mates():
    with pytest.raises(ValueError, match="Native mates"):
        compile_mock({**PLAN, "version": "1.1", "mates": [{"id": "unsupported"}]})


def simulated_revision(tmp_path, monkeypatch):
    from opencad.native.compile import compile_revision
    from opencad.native.protocol import Revise

    base, doc = fake_desktop(tmp_path, monkeypatch)
    source = {
        "features": [
            {
                "source": "pin",
                "operation": "extrude",
                "native": "oc_0_pin",
                "part": 0,
                "edits": ["depth_mm", "radius_mm"],
            }
        ],
        "native_mode": "solid",
        "measurements": {"pin": {}},
    }
    request = Revise(
        session="a" * 32,
        source_job="b" * 32,
        source_sha256="c" * 64,
        depths_mm={"oc_0_pin": 8},
        radii_mm={"oc_0_pin": 6},
        new_configuration="LongPin",
        checks=[{"metric": "z", "target": 8, "tolerance": 0.005}],
    )
    spec = compile_revision(request, source)
    driver = Desktop(base.sw, spec, tmp_path, Types(), lambda: None)
    base.sw.ActivateDoc3.return_value = doc
    doc.GetPathName.side_effect = [
        str(tmp_path / name)
        for name in ("source.SLDPRT", "source.SLDPRT", "part0.SLDPRT", "part0.SLDPRT")
    ]
    feature = doc.FeatureByName.return_value
    feature.Name = "oc_0_pin"
    feature.GetTypeName2.return_value = "ICE"
    feature.GetTypeName.return_value = "Boss"
    feature.GetErrorCode2.return_value = 0
    definition = feature.GetDefinition.return_value
    definition.GetEndCondition.return_value = 0
    definition.GetDepth.side_effect = [0.006, 0.008]
    profile = feature.GetFirstSubFeature.return_value
    profile.GetTypeName2.return_value = "ProfileFeature"
    profile.GetNextSubFeature.return_value = None
    sketch = profile.GetSpecificFeature2.return_value
    arc = Mock()
    arc.GetType.return_value = 1
    arc.IsCircle.return_value = 1
    arc.GetRadius.side_effect = [0.004, 0.006]
    sketch.GetSketchSegments.return_value = [arc]
    doc.SketchManager.ActiveSketch = sketch
    doc.SketchManager.InsertSketch.side_effect = lambda update: setattr(
        doc.SketchManager, "ActiveSketch", None
    )
    doc.GetBodies2.side_effect = [[simulated_box()]]
    doc.ConfigurationManager.ActiveConfiguration.Name = "LongPin"
    return driver, doc, feature, arc


def test_revision_roundtrip_and_units(tmp_path, monkeypatch):
    driver, doc, feature, arc = simulated_revision(tmp_path, monkeypatch)
    state, result = driver.run()
    assert state == "done"
    assert driver.sw.OpenDoc6.call_args_list[0].args[0] == str(tmp_path / "source.SLDPRT")
    assert driver.sw.OpenDoc6.call_args_list[1].args[0] == str(tmp_path / "part0.SLDPRT")
    assert driver.sw.CloseDoc.call_count == 2 and not driver.created
    driver.sw.NewDocument.assert_not_called()
    doc.EditSketch.assert_called_once()
    arc.SetRadius.assert_called_once_with(0.006)
    definition = feature.GetDefinition.return_value
    definition.SetDepth.assert_called_once_with(True, 0.008)
    feature.ModifyDefinition.assert_called_once_with(definition, doc, None)
    definition.ReleaseSelectionAccess.assert_not_called()
    doc.ShowConfiguration2.assert_called_once_with("LongPin")
    assert result["lineage"]["dimensions"] == [
        {"native": "oc_0_pin", "field": "radius_mm", "before": 4, "requested": 6, "measured": 6},
        {"native": "oc_0_pin", "field": "depth_mm", "before": 6, "requested": 8, "measured": 8},
    ]
    assert result["checks"][0]["passed"]
    assert result["files"] == ["part0.SLDPRT", "part0.step"]


@pytest.mark.parametrize(
    "fault", ["depth", "feature", "type", "sketch", "circle", "validation", "configuration"]
)
def test_revision_fails_closed(tmp_path, monkeypatch, fault):
    driver, doc, feature, arc = simulated_revision(tmp_path, monkeypatch)
    definition = feature.GetDefinition.return_value
    if fault == "depth":
        definition.SetDepth.side_effect = NativeError("unsupported")
    if fault == "feature":
        feature.GetErrorCode2.return_value = 1
    if fault == "type":
        feature.GetTypeName.return_value = "Cut"
    if fault == "sketch":
        doc.SketchManager.ActiveSketch.GetSketchSegments.return_value = [arc, arc]
    if fault == "circle":
        arc.SetRadius.return_value = False
    if fault == "validation":
        definition.GetDepth.side_effect = [0.006, 0.007]
    if fault == "configuration":
        doc.ShowConfiguration2.return_value = False
    with pytest.raises(NativeError):
        driver.run()
    assert not driver.created
    if fault == "depth":
        definition.ReleaseSelectionAccess.assert_called_once()
    if fault == "circle":
        doc.SketchManager.InsertSketch.assert_called_once_with(True)


def test_activation_only_revision(tmp_path, monkeypatch):
    driver, doc, _, _ = simulated_revision(tmp_path, monkeypatch)
    driver.spec["revise"].update(
        depths_mm={}, radii_mm={}, new_configuration=None, activate_configuration="LongPin"
    )
    state, result = driver.run()
    assert state == "done" and result["lineage"]["dimensions"] == []
    doc.ShowConfiguration2.assert_called_once_with("LongPin")
    doc.AddConfiguration3.assert_not_called()


def test_mismatched_document_is_never_edited_or_closed(tmp_path, monkeypatch):
    driver, doc, _, _ = simulated_revision(tmp_path, monkeypatch)
    doc.GetPathName.side_effect = [str(tmp_path / "other.SLDPRT")]
    with pytest.raises(NativeError, match="controlled copy"):
        driver.run()
    doc.FeatureByName.assert_not_called()
    driver.sw.CloseDoc.assert_not_called()


def test_partial_open_failure_does_not_leak_document(tmp_path, monkeypatch):
    driver, doc, _, _ = simulated_revision(tmp_path, monkeypatch)

    def partial(path, kind, options, config, error, warning):
        error.value = 1
        return doc

    driver.sw.OpenDoc6.side_effect = partial
    with pytest.raises(NativeError, match="read-back"):
        driver.run()
    driver.sw.CloseDoc.assert_called_once()
    doc.FeatureByName.assert_not_called()
