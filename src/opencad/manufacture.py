"""Manufacturing deliverables. All filenames are owned by the application."""

import csv
import hashlib
import json
import math
from pathlib import Path
from time import perf_counter

import cadquery as cq
from OCP.IGESControl import IGESControl_Writer

from .analysis import compound, interference


def write_json(path, data):
    path.write_text(
        json.dumps(data, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )


def section(s):
    b = s.BoundingBox()
    return cq.Workplane("XY").newObject([s]).section((b.zmin + b.zmax) * 0.5)


def drawing(s, plan, path):
    """Hidden-line removal views, true intersection at half Z and enlarged top center."""
    b = s.BoundingBox()
    views = [
        ("FRONT", s, (0, -1, 0)),
        ("RIGHT", s, (1, 0, 0)),
        ("TOP", s, (0, 0, 1)),
        (f"SECTION Z = {(b.zmin + b.zmax) / 2:.3f}", section(s).val(), (0, 0, 1)),
        ("DETAIL / TOP CENTER 2×", s, (0, 0, 1)),
    ]
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1320" height="760" viewBox="0 0 1320 760">',
        '<rect width="1320" height="760" fill="#fff"/>',
        '<g fill="#153448" font-family="sans-serif" font-size="16">',
        f'<text x="28" y="42" font-size="26">{plan.name} / DIMENSIONS IN mm</text>',
    ]
    for i, (title, part, direction) in enumerate(views):
        x, y = 20 + 430 * (i % 3), 70 + 330 * (i // 3)
        view = cq.exporters.getSVG(
            part,
            dict(
                width=410,
                height=260,
                projectionDir=direction,
                showAxes=False,
                marginLeft=32,
                marginTop=22,
                showHidden=i < 3,
            ),
        )
        inner = view[view.index("<g ") : view.rindex("</svg>")]
        vb = "102.5 65 205 130" if i == 4 else "0 0 410 260"
        svg.extend(
            [
                f'<text x="{x + 10}" y="{y + 18}">{title}</text>',
                f'<svg x="{x}" y="{y + 28}" width="410" height="260" viewBox="{vb}" overflow="hidden">{inner}</svg>',
            ]
        )
    for i, (axis, dim) in enumerate(zip("XYZ", [b.xlen, b.ylen, b.zlen])):
        y = 465 + 70 * i
        svg.append(f'<path d="M912 {y}h340 m-340 -8v16 m340 -16v16" stroke="#4d7384"/>')
        svg.append(f'<text x="1000" y="{y - 12}">OVERALL {axis}   {dim:.4f} mm</text>')
    svg.append('<text x="908" y="690">REFERENCE ONLY / NTS</text></g></svg>')
    path.write_text("\n".join(svg), encoding="utf-8")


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
            out.writerow(
                [safe_cell(key), safe_cell(plan.material.name), m["solids"], m["volume"], m["mass"]]
            )
    timings = {}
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
                cq.exporters.export(
                    shape, str(output), exportType=fmt.upper(), tolerance=0.02, angularTolerance=0.1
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

            render_multiview(parts, directory, width=width)
        elif fmt == "viewer":
            from .viewer import export_viewer

            result = interference(parts)
            write_json(directory / "interference.json", result)
            export_viewer(
                parts, directory, plan.model_dump(mode="json"), result["interference"], previous
            )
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
    write_json(directory / "manifest.json", manifest)
    return manifest
