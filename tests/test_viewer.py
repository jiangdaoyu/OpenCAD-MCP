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
    sheet = {"name": injection, "features": [{"args": {"note": injection}}]}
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
    paths = render_multiview({"ring": ring}, tmp_path, 512)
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
    after = render_multiview({"ring": ring, "insert": insert}, tmp_path, 512)[2]
    new = np.asarray(Image.open(after))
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
