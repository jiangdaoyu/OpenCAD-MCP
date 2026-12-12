"""Manufacturing deliverables. All filenames are owned by the application."""

import csv
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import cadquery as cq
from OCP.IGESControl import IGESControl_Writer

from .analysis import compound, geometry_bounds, interference


def write_json(path, data):
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


def section(s):
    b = geometry_bounds(s)
    return cq.Workplane("XY").newObject([s]).section((b.zmin + b.zmax) * 0.5)


def drawing(s, plan, path):
    """Write the scaled engineering sheet using manufacturing.drawing options."""
    from .drawing import drawing as write_sheet

    write_sheet(s, plan, path)


def flat_channel(width, depth, height, thickness, radius, k_factor):
    """Develop a two-bend 90° U channel from outside dimensions."""
    if min(width, depth, height, thickness, radius) <= 0 or not 0 <= k_factor <= 1:
        raise ValueError("invalid sheet parameters")
    leg = height - radius - thickness
    web = width - 2 * (radius + thickness)
    if min(leg, web) <= 0:
        raise ValueError("bends exceed flange dimensions")
    allowance = math.pi * (radius + k_factor * thickness) / 2
    blank = 2 * leg + web + 2 * allowance
    return dict(
        blank_width=blank,
        depth=depth,
        bend_allowance=allowance,
        bend_lines=[leg + allowance / 2, blank - leg - allowance / 2],
    )


def flat_dxf(path, params):
    import ezdxf

    dims = flat_channel(**params)
    doc = ezdxf.new("R2010")
    doc.units = 4
    doc.layers.add("BEND", color=1)
    space = doc.modelspace()
    x, y = dims["blank_width"], dims["depth"]
    space.add_lwpolyline([(0, 0), (x, 0), (x, y), (0, y)], close=True)
    for u in dims["bend_lines"]:
        space.add_line((u, 0), (u, y), dxfattribs={"layer": "BEND"})
    doc.saveas(path)
    return dims


def safe_cell(value):
    return (
        "'" + value
        if value.lstrip().startswith(("=", "-", "+", "@")) or value.startswith(("\t", "\r", "\n"))
        else value
    )


def package(model, directory, formats=None, previous=None, width=1600):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    plan, parts = model.plan, model.parts
    shape = compound(parts)
    write_json(directory / "plan.json", plan.model_dump(mode="json"))
    write_json(directory / "report.json", model.report)
    with (directory / "bom.csv").open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(["component", "material", "solids", "volume_mm3", "mass_kg"])
        for key, m in model.report["components"].items():
            material = plan.material_for(key)
            out.writerow([safe_cell(key), safe_cell(material.name), m["solids"], m["volume"], m["mass"]])
    if schedule := model.report.get("hardware"):
        from .procurement import write_schedule

        write_json(directory / "hardware.json", schedule)
        write_schedule(schedule, directory / "procurement.csv", safe_cell)
    timings = {}
    views = None
    for fmt in dict.fromkeys(formats if formats is not None else plan.exports):
        then = perf_counter()
        if fmt in {"step", "brep", "stl", "3mf"}:
            output = directory / ("model." + fmt)
            if fmt == "step":
                shape.exportStep(str(output))
            elif fmt == "brep":
                if not shape.exportBrep(str(output)):
                    raise ValueError("BREP export failed")
            else:
                # Both mesh writers attach triangulations to their input faces.
                # Keep the component shapes pristine for later exports and checks.
                cq.exporters.export(
                    shape.copy(mesh=False),
                    str(output),
                    exportType=fmt.upper(),
                    tolerance=0.02,
                    angularTolerance=0.1,
                )
            if not output.is_file() or not output.stat().st_size:
                raise ValueError("empty export")
        elif fmt == "iges":
            writer = IGESControl_Writer("MM", 1)
            if not writer.AddShape(shape.wrapped) or not writer.Write(str(directory / "model.iges")):
                raise ValueError("IGES export failed")
        elif fmt == "dxf":
            from .fabrication import fabricate

            fabricate(model, directory)
            cq.exporters.export(section(shape), str(directory / "section.dxf"))
            channel = plan.resolved().manufacturing.get("u_channel")
            if channel:
                write_json(directory / "flat.json", flat_dxf(directory / "flat.dxf", channel))
        elif fmt == "drawing":
            drawing(shape, plan, directory / "drawing.svg")
        elif fmt == "png":
            from .viewer import render_multiview

            views = render_multiview(parts, directory, width=width)
        elif fmt == "viewer":
            from .viewer import export_viewer

            result = interference(parts)
            write_json(directory / "interference.json", result)
            export_viewer(
                parts,
                directory,
                plan.model_dump(mode="json"),
                result["interference"],
                previous,
                checks=model.report.get("checks"),
            )
        elif fmt == "inspection":
            from .inspection import write_inspection

            write_inspection(model, directory / "inspection.csv")
        elif fmt == "fcstd":
            from .freecad import export_fcstd

            export_fcstd(plan, directory / "model.FCStd")
        else:
            raise ValueError("unsupported export format")
        timings[fmt] = perf_counter() - then
    manifest = dict(
        seconds=timings,
        sha256={
            p.name: hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(directory.iterdir())
            if p.is_file() and p.name != "manifest.json"
        },
    )
    if views is not None:
        manifest["views"] = views
    write_json(directory / "manifest.json", manifest)
    return manifest
