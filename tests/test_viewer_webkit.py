"""Opt-in browser acceptance on a logged-in Mac with Swift and WebGL 2."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import cadquery as cq
import pytest

from opencad.analysis import interference
from opencad.viewer import export_viewer


@pytest.mark.skipif(
    sys.platform != "darwin" or os.environ.get("OPENCAD_TEST_WEBKIT") != "1",
    reason="Set OPENCAD_TEST_WEBKIT=1 in a macOS desktop session",
)
def test_interactive_viewer_in_webkit(tmp_path):
    parts = {
        "unit.base": cq.Workplane().box(100, 60, 8).val(),
        "unit.pin": cq.Solid.makeCylinder(12, 20),
    }
    before = {"base": cq.Workplane().box(110, 64, 10).val()}
    hit = interference(parts)["interference"]
    export_viewer(parts, tmp_path, {"name": "Assembly"}, hit, before)
    harness = Path(__file__).with_suffix(".swift")
    compiler = shutil.which("swiftc")
    assert compiler, "Install Apple command line tools for the native browser test"
    with tempfile.TemporaryDirectory(dir=tmp_path) as cache:
        subprocess.run(
            [compiler, "-module-cache-path", cache, str(harness), "-o", "inspect-viewport"],
            check=True,
            cwd=tmp_path,
            timeout=180,
        )
    subprocess.run([str(tmp_path / "inspect-viewport")], cwd=tmp_path, check=True, timeout=50)
