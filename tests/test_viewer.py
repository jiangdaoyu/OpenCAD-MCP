"""CAD-derived model provenance, offline packaging and CPU visibility."""

import base64
import hashlib
import json
import math
from pathlib import Path

import cadquery as cq
import numpy as np
import pytest
from PIL import Image

from opencad.viewer import export_viewer, render_multiview


def _scene(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    payload = text.split('<script id="scene" type="application/json">')[1].split("</script>")[0]
    return json.loads(payload)


def test_offline_html_and_expression_injection(tmp_path):
    injection = "</script><script>window.unsafe=true</script>"
    model = cq.Solid.makeBox(12, 8, 4)
    sheet = {
        "name": injection,
        "features": [{"args": {"note": injection}}],
        "checks": [dict(metric="x", target=injection, tolerance=0, measured=12, passed=True)],
    }
    previous = {"box": cq.Solid.makeBox(10, 8, 4)}
    clash = [{"a": "case.box", "b": "case.pin", "center": [1, 2, 3], "volume_mm3": 1.2}]
    path = export_viewer({"case.box": model, "case.pin": model}, tmp_path, sheet, clash, previous)
    html = path.read_text(encoding="utf-8")
    assert injection not in html
    assert html.count("<script") == 2
    assert 'src="http' not in html and "connect-src 'none'" in html
    assert "three.js authors" in html and "Permission is hereby granted" in html
    for tag in ("style", "script"):
        code = html.split(f"<{tag}>")[1].split(f"</{tag}>")[0]
        digest = base64.b64encode(hashlib.sha256(code.encode()).digest()).decode()
        assert f"{tag}-src 'sha256-{digest}'" in html
    scene = _scene(path)
    assert scene["name"] == injection
    assert scene["checks"][0]["target"] == injection
    assert "measured" not in scene["checks"][0] and "passed" not in scene["checks"][0]
    assert scene["interference"] == clash
    assert scene["previous"][0]["indices"]
    assert scene["size"] == pytest.approx([12, 8, 4])
    part = scene["parts"][0]
    assert len(part["edges"]) == 12
    assert len(part["faces"]) == 6
    assert part["volumes"] == pytest.approx([384])
    assert all(f["body"] == 0 for f in part["faces"])
    assert sum(f["area"] for f in part["faces"]) == pytest.approx(model.Area())
    assert sum(e["length"] for e in part["edges"]) == pytest.approx(96)


def test_package_embeds_current_resolved_checks(tmp_path):
    from opencad.engine import build
    from opencad.ir import Plan
    from opencad.manufacture import package

    plan = Plan(
        name="review",
        parameters={"height": 6},
        features=[dict(id="block", op="box", args=dict(length=25, width=15, height="=height"))],
        checks=[
            dict(component="block", metric="z", target="=height", tolerance=1e-8),
            dict(metric="z", target=7, tolerance=0.1),
            dict(
                metric="face_distance",
                selector={"normal": [0, 0, 1]},
                second={"normal": [0, 0, -1]},
                target="=height",
                tolerance=0.01,
            ),
        ],
    )
    model = build(plan, accept=False)
    # Calling the original positional API must never invent measurements.
    path = export_viewer(model.parts, tmp_path, plan.model_dump(mode="json"), [])
    target = _scene(path)["checks"][0]
    assert target["target"] == "=height" and "measured" not in target
    package(model, tmp_path, formats=["viewer"])
    rows = _scene(path)["checks"]
    assert rows == model.report["checks"]
    assert rows[0]["component"] == "block" and rows[0]["target"] == 6
    assert rows[1]["component"] is None and rows[1]["measured"] == 6
    assert [row["passed"] for row in rows] == [True, False, True]


def test_precision_and_multibody_metadata(tmp_path):
    one = cq.Solid.makeCylinder(0.1, 0.3)
    two = cq.Solid.makeSphere(0.1, angleDegrees1=-90).translate((0.4, 0, 0))
    assembly = cq.Compound.makeCompound([one, two]).translate((10**7, 10**7, 0))
    data = _scene(export_viewer({"assy": assembly}, tmp_path, {}, []))["parts"][0]
    assert {f["body"] for f in data["faces"]} == {0, 1}
    assert max(map(abs, data["positions"])) < 1
    assert sorted(data["volumes"]) == pytest.approx(sorted([one.Volume(), two.Volume()]))
    circle = next(e for e in data["edges"] if e["kind"] == "CIRCLE")
    assert circle["length"] == pytest.approx(math.pi / 5)
    assert circle["points"][:3] == circle["points"][-3:]


def test_headless_visibility_preserves_bore_and_depth(tmp_path):
    ring = cq.Workplane().circle(10).circle(5).extrude(4).val()
    views = render_multiview({"ring": ring}, tmp_path, 512)
    paths = [tmp_path / view["file"] for view in views.values()]
    assert [p.stem for p in paths] == ["front", "side", "top", "iso"]
    for p in paths:
        with Image.open(p) as image:
            assert image.size == (512, 384)
            assert np.std(np.asarray(image)) > 15
    top = np.asarray(Image.open(paths[2]))
    assert np.array_equal(top[192, 256], top[0, 0])
    assert not np.array_equal(top[192, 366], top[0, 0])
    # The lower insert should be visible through the bore only. The ring must
    # occlude its outer annulus even if the insert is submitted last.
    insert = cq.Solid.makeCylinder(9, 1).translate((0, 0, -2))
    after = render_multiview({"ring": ring, "insert": insert}, tmp_path, 512)
    new = np.asarray(Image.open(tmp_path / after["top"]["file"]))
    assert not np.array_equal(new[192, 256], top[192, 256])
    np.testing.assert_allclose(new[192, 366], top[192, 366], atol=1)


def test_reject_unbounded_or_empty_previews(tmp_path):
    for width in (100, 16384, -1, True, 500.5):
        with pytest.raises(ValueError, match="width"):
            render_multiview({}, tmp_path, width)
    with pytest.raises(ValueError, match="At least one"):
        export_viewer({}, tmp_path, {}, [])
    with pytest.raises(ValueError, match="displayable faces"):
        export_viewer({"curve": cq.Edge.makeCircle(5)}, tmp_path, {}, [])


def test_split_solids_keep_all_face_owners(tmp_path):
    stock = cq.Solid.makeBox(12, 10, 8)
    shape = stock.split(cq.Solid.makeBox(4, 12, 10, (0, -1, -1)))
    data = _scene(export_viewer({"split": shape}, tmp_path, {}, []))["parts"][0]
    shared = [f for f in data["faces"] if len(f["owners"]) > 1]
    assert len(shared) == 1
    assert shared[0]["body"] is None
    assert shared[0]["owners"] == [0, 1]
    assert shared[0]["area"] == pytest.approx(80)
    for i, volume in enumerate(data["volumes"]):
        faces = [f for f in data["faces"] if i in f["owners"]]
        assert len(faces) == 6
        length = volume / 80
        assert sum(f["area"] for f in faces) == pytest.approx(2 * (80 + 18 * length))


def test_ellipse_perimeter_and_small_bore_sampling(tmp_path):
    from scipy.special import ellipe

    ellipse = cq.Workplane("XY").ellipse(100, 20).extrude(5).val()
    block = cq.Solid.makeBox(500, 10, 5)
    stock = block.cut(cq.Solid.makeCylinder(0.05, 10, (250, 5, -2)))
    scene = _scene(export_viewer({"e": ellipse, "b": stock}, tmp_path, {}, []))
    lengths = [e["length"] for e in scene["parts"][0]["edges"] if e["kind"] == "ELLIPSE"]
    assert len(lengths) == 2
    assert lengths == pytest.approx([400 * ellipe(0.96)] * 2, abs=1e-8)
    circles = [e for e in scene["parts"][1]["edges"] if e["kind"] == "CIRCLE"]
    assert len(circles) == 2
    for edge in circles:
        points = np.array(edge["points"]).reshape(-1, 3)
        assert len(points) >= 65
        assert np.ptp(points, axis=0)[:2] == pytest.approx([0.1, 0.1], abs=0.00015)


def test_remote_parts_keep_local_precision_and_warn_on_scale(tmp_path):
    thin = cq.Solid.makeBox(0.1, 2, 2)
    scene = _scene(
        export_viewer({"remote": thin.translate((10**7, 0, 0)), "local": thin}, tmp_path, {}, [])
    )
    assert scene["precision_warning"]
    assert scene["float32_spacing_mm"] > 0.1
    for p, minimum in zip(scene["parts"], (10**7, 0), strict=True):
        vertices = np.array(p["positions"], dtype=np.float32).reshape(-1, 3)
        assert np.ptp(vertices[:, 0]) == pytest.approx(0.1)
        x = vertices[:, 0].astype(np.float64) + p["offset"][0] + scene["origin"][0]
        assert x.min() == pytest.approx(minimum, abs=1e-7)


def test_orthographic_camera_registration_and_pixel_scale(tmp_path):
    shape = cq.Solid.makeBox(40, 24, 14, (23, -31, 101))
    views = render_multiview({"box": shape}, tmp_path, 511)
    assert len(list(tmp_path.iterdir())) == 4
    json.dumps(views, allow_nan=False)
    for name, meta in views.items():
        assert meta["file"] == name + ".png" and meta["projection"] == "orthographic"
        assert (meta["width_px"], meta["height_px"]) == (511, 383)
        axes = np.array([meta["right_axis"], meta["up_axis"], meta["toward_camera"]])
        np.testing.assert_allclose(axes @ axes.T, np.eye(3), atol=1e-12)
        assert np.linalg.det(axes) == pytest.approx(1)
        np.testing.assert_allclose(meta["world_center_mm"], [43, -19, 108], atol=1e-9)
        cx, cy = meta["center_px"]
        # Project the eight CAD corners independently and compare against the
        # raster silhouette. Permit antialiasing but no camera scale drift.
        vertices = np.array([p.Center().toTuple() for p in shape.Vertices()])
        xy = (vertices - meta["world_center_mm"]) @ axes[:2].T / meta["mm_per_pixel"]
        expected = xy * [1, -1] + [cx, cy]
        img = np.asarray(Image.open(tmp_path / meta["file"]))
        y, x = np.where(img[:, :, 0] < 220)
        np.testing.assert_allclose(expected.min(axis=0), [x.min(), y.min()], atol=1.5)
        np.testing.assert_allclose(expected.max(axis=0), [x.max(), y.max()], atol=1.5)
    assert views["front"]["right_axis"] == pytest.approx([1, 0, 0])
    assert views["front"]["up_axis"] == pytest.approx([0, 0, 1])
    assert views["side"]["right_axis"] == pytest.approx([0, 1, 0])
    assert views["top"]["up_axis"] == pytest.approx([0, 1, 0])


def test_manifest_carries_complete_calibration(tmp_path):
    from opencad.engine import build
    from opencad.ir import Plan
    from opencad.manufacture import package

    plan = Plan(
        name="registration",
        features=[{"id": "solid", "op": "box", "args": {"length": 25, "width": 15, "height": 6}}],
    )
    report = package(build(plan), tmp_path, formats=["png"], width=384)
    stored = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert report["views"] == stored["views"]
    assert list(report["views"]) == ["front", "side", "top", "iso"]
    for view in report["views"].values():
        assert view["file"] in report["sha256"]
    assert report["views"]["front"]["mm_per_pixel"] != report["views"]["side"]["mm_per_pixel"]
