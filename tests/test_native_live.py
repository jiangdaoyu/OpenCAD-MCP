"""Opt-in live acceptance. Run manually on a dedicated licensed Windows desktop only."""

import os
import sys
import threading

import pytest

from opencad.native.compile import compile_plan
from opencad.native.protocol import Submit
from opencad.native.service import execute, file_manifest

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.getenv("OPENCAD_TEST_SOLIDWORKS") != "1",
    reason="Requires explicit live authorization and an idle, licensed SOLIDWORKS desktop",
)


@pytest.mark.parametrize("length", [40.0, 48.0])
def test_live_plate_and_cross_engine_step(length, tmp_path):
    """Rebuild the same IR with two lengths and compare native read-back to OCCT."""
    import cadquery as cq

    from opencad.engine import build
    from opencad.ir import Plan

    plan = {
        "version": "1.0",
        "name": "Witness",
        "parameters": {"length": length},
        "features": [
            {"id": "stock", "op": "box", "args": {"length": "=length", "width": 20, "height": 8}}
        ],
        "exports": ["step"],
        "checks": [
            {"metric": "x", "target": "=length", "tolerance": 0.005},
            {"metric": "volume", "target": "=length*20*8", "tolerance": 0.05},
        ],
    }
    spec = compile_plan(Submit(session="0" * 32, plan=plan))
    state, result = execute(spec, tmp_path, threading.Event(), 180)
    assert state == "done", result
    files = file_manifest(tmp_path, result["files"])
    assert set(files) == {"part0.step", "part0.SLDPRT"}
    assert all(c["passed"] for c in result["checks"])
    open_model = build(Plan.model_validate(plan))
    step = cq.importers.importStep(str(tmp_path / "part0.step")).val()
    assert step.isValid() and len(step.Solids()) == 1
    assert step.Volume() == pytest.approx(open_model.report["total"]["volume"], abs=0.05)
    assert result["measurements"]["stock"]["volume"] == pytest.approx(step.Volume(), abs=0.05)
    print({"revision": result["revision"], "checks": result["checks"], "files": files})


@pytest.mark.skipif(
    os.getenv("OPENCAD_TEST_SW_FULL") != "1", reason="Needs trusted assembly and drawing templates"
)
def test_live_assembly_and_drawing(tmp_path):
    plan = {
        "name": "Pair",
        "features": [
            {"id": "left", "op": "box", "args": {"length": 20, "width": 10, "height": 10}},
            {"id": "right", "op": "translate", "inputs": ["left"], "args": {"offset": [25, 0, 0]}},
        ],
        "outputs": ["left", "right"],
        "checks": [{"metric": "x", "target": 45, "tolerance": 0.01}],
    }
    spec = compile_plan(
        Submit.model_validate(
            {"session": "0" * 32, "plan": plan, "options": {"formats": ["sldasm", "slddrw", "bmp"]}}
        )
    )
    state, result = execute(spec, tmp_path, threading.Event(), 180)
    assert state == "done", result
    files = file_manifest(tmp_path, result["files"])
    assert set(files) == {
        "part0.SLDPRT",
        "part1.SLDPRT",
        "assembly.SLDASM",
        "drawing.SLDDRW",
        "view.bmp",
    }
    assert (tmp_path / "view.bmp").read_bytes()[:2] == b"BM"
    print({"revision": result["revision"], "checks": result["checks"], "files": files})
