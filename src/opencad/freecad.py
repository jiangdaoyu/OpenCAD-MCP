"""Optional FreeCADCmd exporter for a strict, editable CAD-IR subset."""

import ast
import json
import math
import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from zipfile import BadZipFile, ZipFile

from .ir import Plan, bounded

_PRIMITIVES = {
    "box": ("Part::Box", {"length": "Length", "width": "Width", "height": "Height"}),
    "cylinder": ("Part::Cylinder", {"radius": "Radius", "height": "Height"}),
    "sphere": ("Part::Sphere", {"radius": "Radius"}),
    "cone": ("Part::Cone", {"r1": "Radius1", "r2": "Radius2", "height": "Height"}),
}
_BOOLEANS = {"cut": "Part::Cut", "fuse": "Part::Fuse", "intersect": "Part::Common"}
SUPPORTED = (*_PRIMITIVES, *_BOOLEANS, "translate", "assembly")
_OPERATORS = {ast.Add: "+", ast.Sub: "-", ast.Mult: "*", ast.Div: "/"}


def _command() -> Path | None:
    """Only use an installed command or a path explicitly configured by the host."""
    configured = os.environ.get("OPENCAD_FREECAD_CMD")
    if configured:
        candidates = [Path(configured)]
    else:
        candidates = [
            Path(match) for name in ("FreeCADCmd", "freecadcmd") if (match := shutil.which(name))
        ]
        candidates.append(Path("/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd"))
    for binary in candidates:
        if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
            continue
        if os.name == "nt" and binary.suffix.lower() != ".exe":
            continue
        return binary.resolve()
    return None


def available() -> bool:
    """Discovery only. Export still requires the Part and Spreadsheet workbenches."""
    return _command() is not None


def _formula(value, cells: dict[str, str], prefix: str = "") -> str:
    """Translate arithmetic to FreeCAD's expression grammar. Never pass raw IR text."""

    def emit(n: ast.AST) -> str:
        if isinstance(n, ast.Constant):
            return repr(bounded(n.value))
        if isinstance(n, ast.Name) and n.id in cells:
            return prefix + cells[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            return ("(-" + emit(n.operand) + ")") if isinstance(n.op, ast.USub) else emit(n.operand)
        if isinstance(n, ast.BinOp) and type(n.op) in _OPERATORS:
            return f"({emit(n.left)} {_OPERATORS[type(n.op)]} {emit(n.right)})"
        raise ValueError("Unsupported FreeCAD expression")

    if isinstance(value, str) and value.startswith("="):
        return emit(ast.parse(value[1:].strip(), mode="eval").body)
    return repr(bounded(value))


def _request(plan: Plan) -> dict:
    """Map controlled object types, property names and references before spawning."""
    if plan.component_materials:
        raise ValueError("FCStd does not translate component_materials")
    if any(plan.origin) or plan.joints or plan.mates:
        raise ValueError("FCStd requires zero global origin and no joints or mates")
    resolved = plan.resolved()
    cells = {name: f"B{i}" for i, name in enumerate(resolved.parameters, 1)}
    rows = []
    for key in cells:
        raw = plan.parameters[key]
        rows.append([key, ("=" if isinstance(raw, str) else "") + _formula(raw, cells)])
    objects = []
    for f in plan.features:
        properties = {}
        if f.op in _PRIMITIVES:
            kind, mapping = _PRIMITIVES[f.op]
            if f.inputs or f.args.keys() != mapping.keys():
                raise ValueError(f"Invalid {f.op} arguments for FCStd")
            properties = {prop: f.args[arg] for arg, prop in mapping.items()}
        elif f.op in _BOOLEANS:
            kind = _BOOLEANS[f.op]
            if len(f.inputs) != 2 or f.args:
                raise ValueError("FCStd Boolean requires exactly two operands")
        elif f.op == "translate":
            kind = "Part::Compound"
            offset = f.args.get("offset")
            if (
                len(f.inputs) != 1
                or set(f.args) != {"offset"}
                or not isinstance(offset, list)
                or len(offset) != 3
            ):
                raise ValueError("Invalid FCStd translation")
            properties = dict(zip(("Placement.Base.x", "Placement.Base.y", "Placement.Base.z"), offset))
        elif f.op == "assembly":
            kind = "Part::Compound"
            if not f.inputs or f.args:
                raise ValueError("FCStd static assembly requires member inputs only")
        else:
            raise ValueError(f"Unsupported FCStd feature {f.id} ({f.op})")
        dimensions = {}
        for key, value in properties.items():
            if isinstance(value, str) and value.startswith("="):
                dimensions[key] = "(" + _formula(value, cells, "Parameters.") + ") * 1 mm"
            else:
                dimensions[key] = bounded(value)
        objects.append({"label": f.id, "kind": kind, "inputs": f.inputs, "dimensions": dimensions})
    return {"rows": rows, "objects": objects, "outputs": plan.outputs or [plan.features[-1].id]}


# This script is immutable across plans. The worker uses fixed, private filenames.
# FreeCADCmd may import the script as a module, so there is no __main__ guard.
_WORKER = r"""
import json
from pathlib import Path

import FreeCAD as App
import Part
import Spreadsheet

root = Path(__file__).resolve().parent
job = json.loads((root / "job.json").read_text(encoding="utf-8"))
doc = App.newDocument("OpenCAD")
if job["rows"]:
    sheet = doc.addObject("Spreadsheet::Sheet", "Parameters")
    for number, (name, value) in enumerate(job["rows"], 1):
        sheet.set("A" + str(number), "'" + name)
        sheet.set("B" + str(number), value)
    doc.recompute()

objects = {}
for number, spec in enumerate(job["objects"], 1):
    obj = doc.addObject(spec["kind"], "Operation%03d" % number)
    obj.Label = spec["label"]
    parents = [objects[key] for key in spec["inputs"]]
    if spec["kind"] == "Part::Compound":
        obj.Links = parents
    elif parents:
        obj.Base, obj.Tool = parents
        if spec["kind"] == "Part::Fuse":
            obj.Refine = True
    for prop, value in spec["dimensions"].items():
        if isinstance(value, str):
            obj.setExpression(prop, value)
        elif prop.startswith("Placement.Base."):
            placement = obj.Placement
            point = placement.Base
            setattr(point, prop[-1], value)
            placement.Base = point
            obj.Placement = placement
        else:
            setattr(obj, prop, value)
    obj.Visibility = spec["label"] in job["outputs"]
    objects[spec["label"]] = obj

doc.recompute()
for obj in objects.values():
    if "Invalid" in obj.State or obj.Shape.isNull() or not obj.Shape.isValid():
        raise ValueError("Failed FreeCAD recompute")
names = [objects[key].Name for key in job["outputs"]]
filename = str(root / "result.FCStd")
doc.saveAs(filename)
App.closeDocument(doc.Name)
doc = App.openDocument(filename)
doc.recompute()
volumes = []
for name in names:
    obj = doc.getObject(name)
    if "Invalid" in obj.State or obj.Shape.isNull() or not obj.Shape.isValid():
        raise ValueError("Failed FreeCAD reload")
    volumes.extend(s.Volume for s in obj.Shape.Solids)
App.closeDocument(doc.Name)
(root / "verified.json").write_text(json.dumps(sorted(volumes), allow_nan=False), encoding="utf-8")
"""


def _run(command: Path, work: Path, request: dict) -> None:
    script = work / "opencad_export.py"
    script.write_text(_WORKER, encoding="utf-8")
    (work / "job.json").write_text(json.dumps(request, allow_nan=False), encoding="utf-8")
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "LANG") if k in os.environ}
    env.update(
        dict.fromkeys(
            (
                "HOME",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "TEMP",
                "TMP",
                "TMPDIR",
                "FREECAD_USER_HOME",
                "FREECAD_USER_DATA",
                "FREECAD_USER_TEMP",
                "FREECAD_USER_CACHE",
            ),
            str(work),
        )
    )
    env.update(PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1", OMP_NUM_THREADS="1")
    try:
        subprocess.run(
            [str(command), str(script)],
            cwd=work,
            env=env,
            shell=False,
            check=True,
            timeout=90,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError("FreeCADCmd export timed out") from exc
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError("FreeCADCmd could not export this plan") from exc


def export_fcstd(plan: Plan, path: Path) -> None:
    """Publish only after a successful save, reopen and volume comparison."""
    destination = Path(path)
    if destination.suffix.lower() != ".fcstd":
        raise ValueError("Expected an FCStd output path")
    request = _request(plan)
    command = _command()
    if command is None:
        raise RuntimeError("FreeCADCmd unavailable. Set OPENCAD_FREECAD_CMD to its absolute path.")
    from .engine import build

    reference = build(plan)
    expected = sorted(body.Volume() for part in reference.parts.values() for body in part.Solids())
    if not expected:
        raise ValueError("FCStd requires solid outputs")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent.resolve(), prefix=".fcstd-") as tmp:
        work = Path(tmp)
        _run(command, work, request)
        result = work / "result.FCStd"
        try:
            volumes = json.loads((work / "verified.json").read_text(encoding="utf-8"))
            if len(volumes) != len(expected) or not all(
                math.isclose(v, ref, rel_tol=1e-7, abs_tol=1e-9) for v, ref in zip(volumes, expected)
            ):
                raise ValueError("FreeCAD solid count or volume differs from CAD-IR")
            with ZipFile(result) as archive:
                if "Document.xml" not in archive.namelist() or archive.testzip() is not None:
                    raise ValueError("Corrupt FCStd archive")
        except (OSError, BadZipFile, json.JSONDecodeError) as exc:
            raise RuntimeError("FreeCADCmd did not verify a saved FCStd document") from exc
        os.replace(result, destination)
