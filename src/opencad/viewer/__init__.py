"""Create shareable offline CAD previews without exporting modeling capabilities."""

import base64
import hashlib
import json
from importlib.resources import files
from pathlib import Path
from string import Template

import cadquery as cq
import numpy as np

from .mesh import meshes
from .raster import render_multiview

__all__ = ["export_viewer", "render_multiview"]


def _asset(name: str) -> str:
    return files(__package__).joinpath(name).read_text(encoding="utf-8")


def _digest(code: str) -> str:
    return base64.b64encode(hashlib.sha256(code.encode("utf-8")).digest()).decode("ascii")


def export_viewer(
    parts: dict[str, cq.Shape],
    directory: Path,
    plan: dict,
    interference: list[dict],
    previous: dict[str, cq.Shape] | None = None,
    *,
    checks: list[dict] | None = None,
) -> Path:
    """Embed current report checks, or show only the plan's unmeasured requirements."""
    current = meshes(parts, inspectable=True)
    old = meshes(previous, inspectable=False) if previous else []
    bounds = np.array([m.bounds for m in current])
    low = bounds[:, :3].min(axis=0)
    high = bounds[:, 3:].max(axis=0)
    origin = (low + high) / 2
    # Local vertex buffers retain more detail. A large offset relative to
    # the camera can still introduce float32 error in the graphics pipeline.
    all_bounds = np.array([m.bounds for m in current + old]).reshape(-1, 3)
    extent = np.max(np.abs(all_bounds - origin))
    step_mm = float(np.spacing(np.float32(extent)))
    # Report rows already contain resolved targets and selectors. Never pair
    # measurements with plan expressions by position or by metric name.
    fields = ("component", "metric", "selector", "second", "target", "tolerance")
    if checks:
        fields += ("measured", "error", "passed")
    scene = {
        "float32_spacing_mm": step_mm,
        "precision_warning": step_mm >= 0.001,
        "parts": [m.document(origin) for m in current],
        "previous": [m.document(origin) for m in old],
        "origin": origin.tolist(),
        "size": (high - low).tolist(),
        "name": plan.get("name", "Assembly"),
        "parameters": plan.get("parameters", {}),
        "checks": [{key: item.get(key) for key in fields} for item in checks or plan.get("checks", [])],
        "features": [
            {key: item.get(key) for key in ("id", "op", "inputs", "args")}
            for item in plan.get("features", [])
        ],
        "interference": interference,
    }
    # A literal '<' in a JSON string can end the script data element in HTML.
    payload = json.dumps(scene, separators=(",", ":"), allow_nan=False).replace("<", r"\u003c")
    code = (
        "/*\n"
        + _asset("THREE-LICENSE.txt")
        + "\n*/\n"
        + _asset("three.min.js")
        + "\n"
        + _asset("viewer.js")
    )
    style = _asset("viewer.css")
    html = Template(_asset("viewer.html")).substitute(
        code_hash=_digest(code), style_hash=_digest(style), code=code, style=style, data=payload
    )
    destination = Path(directory) / "viewer.html"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(html, encoding="utf-8", newline="\n")
    return destination
