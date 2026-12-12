"""Millimetre-scale engineering sheets derived from the current OCCT model."""

from __future__ import annotations

from dataclasses import dataclass
from math import dist, hypot, isclose
from pathlib import Path
from typing import Annotated, Literal
from xml.etree import ElementTree as ET

import cadquery as cq
from OCP.BRepLib import BRepLib
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt
from OCP.HLRAlgo import HLRAlgo_Projector
from OCP.HLRBRep import HLRBRep_Algo, HLRBRep_HLRToShape
from pydantic import BaseModel, ConfigDict, Field

from .analysis import geometry_bounds, surface_area
from .fabrication import _holes
from .ir import Plan

Positive = Annotated[float, Field(gt=0, le=1e8)]
Tolerance = Annotated[float, Field(ge=1e-6, le=1e4)]
PAPER = {"A4": (297, 210), "A3": (420, 297), "A2": (594, 420)}
INK, BLUE, MUTED, RULE = "#142a3b", "#125878", "#506777", "#b0c1cb"


class _Options(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Detail(_Options):
    center: list[float] = Field(min_length=2, max_length=2)
    radius: Positive
    magnification: float = Field(default=2, gt=1, le=100)


class Flatness(_Options):
    type: Literal["flatness"]
    surface: Literal["+Z"]
    value: Tolerance


class DrawingOptions(_Options):
    paper: Literal["A2", "A3", "A4"] = "A3"
    scale: float | None = Field(default=None, ge=1e-5, le=1000)
    revision: str = Field(default="A", pattern=r"^[a-zA-Z0-9._-]{1,8}$")
    decimals: int = Field(default=2, ge=0, le=5)
    hidden: bool = True
    section_y: float | None = None
    detail: Detail | None = None
    tolerances: dict[Literal["x", "y", "z", "diameter", "pitch"], Tolerance] = Field(
        default_factory=dict
    )
    gdt: Flatness | None = None


def _number(value):
    return f"{value:.6f}".rstrip("0").rstrip(".") or "0"


def _tag(parent, tag, **attrs):
    values = {
        k.replace("_", "-"): _number(v) if isinstance(v, (float, int)) else v for k, v in attrs.items()
    }
    return ET.SubElement(parent, tag, values)


def _text(parent, x, y, value, size=3, *, color=INK, align="start", bold=False, max_width=None, **attrs):
    label = str(value)
    if any(not c.isprintable() for c in label):
        raise ValueError("Drawing labels must contain printable text only")
    if max_width:
        # Preserve text in the document, including non-Latin material names.
        weight = sum(0.68 if ord(c) < 256 else 1 for c in label)
        if size * weight > max_width:
            size = max(size * 0.76, max_width / weight)
        if size * weight > max_width:
            attrs.update(textLength=max_width, lengthAdjust="spacingAndGlyphs")
    elem = _tag(
        parent,
        "text",
        x=x,
        y=y,
        font_size=size,
        fill=color,
        text_anchor=align,
        font_weight="600" if bold else "400",
        **attrs,
    )
    elem.text = label
    return elem


def _line(parent, p, q, *, color=INK, width=0.25, **attrs):
    return _tag(
        parent, "line", x1=p[0], y1=p[1], x2=q[0], y2=q[1], stroke=color, stroke_width=width, **attrs
    )


def _path(points):
    return "M" + " ".join(_number(x) + "," + _number(y) for x, y in points)


def _ratio(scale):
    return f"{scale:g}:1" if scale >= 1 else f"1:{1 / scale:g}"


def _project(shape, normal, right, hidden):
    """Extract the projected OCCT curves with a specified world-space horizontal axis."""
    frame = gp_Ax2(gp_Pnt(), gp_Dir(*normal), gp_Dir(*right))
    projection = HLRBRep_Algo()
    projection.Add(shape.wrapped)
    projection.Projector(HLRAlgo_Projector(frame))
    projection.Update()
    projection.Hide()
    curves = HLRBRep_HLRToShape(projection)

    def edges(*groups):
        result = []
        for group in groups:
            if not group.IsNull():
                BRepLib.BuildCurves3d_s(group, 1e-7)
                result.extend(cq.Shape.cast(group).Edges())
        return result

    visible = edges(curves.VCompound(), curves.OutLineVCompound(), curves.Rg1LineVCompound())
    if not visible:
        raise ValueError("No visible edges in drawing projection")
    obscured = edges(curves.HCompound(), curves.OutLineHCompound()) if hidden else []
    return visible, obscured


def _trace(edges, deflection):
    lines = []
    for edge in edges:
        points = [(v.x, v.y) for v in edge.sample(float(deflection))[0]]
        if len(points) < 2:
            raise ValueError("Empty projected edge")
        if edge.IsClosed():
            points.append(points[0])
        lines.append(points)
    return lines


@dataclass(frozen=True)
class View:
    cx: float
    cy: float
    u: float
    v: float
    scale: float

    def xy(self, point):
        return self.cx + (point[0] - self.u) * self.scale, self.cy - (point[1] - self.v) * self.scale

    def plot(self, parent, traces):
        for group, style, width, color in [
            (traces[1], "hidden", 0.19, MUTED),
            (traces[0], "visible", 0.4, INK),
        ]:
            if group:
                attrs = {"stroke_dasharray": "2,1.15"} if style == "hidden" else {}
                _tag(
                    parent,
                    "path",
                    d=" ".join(_path(map(self.xy, line)) for line in group),
                    fill="none",
                    data_layer=style,
                    stroke=color,
                    stroke_width=width,
                    stroke_linejoin="round",
                    **attrs,
                )


def _section(shape, box, y):
    center = box.center
    if not box.ymin + 1e-7 < y < box.ymax - 1e-7:
        raise ValueError("section_y must lie strictly within the model Y range")
    plane = cq.Workplane("XZ", origin=(center.x, y, center.z)).rect(box.xlen + 2, box.zlen + 2).val()
    face = cq.Face.makeFromWires(plane)
    cuts = []
    for solid in shape.Solids():
        b = geometry_bounds(solid)
        if b.ymin < y < b.ymax:
            cuts.extend(solid.intersect(face).Faces())
    if not cuts:
        raise ValueError("section_y misses all solid interiors")
    return cuts


def _hatch(parent, view, faces):
    total_area = 0.0
    for face in faces:
        area = surface_area(face)
        total_area += area
        paths = []
        for wire in face.Wires():
            vertices = wire.sample(0.01 / view.scale)[0]
            if len(vertices) < 3:
                raise ValueError("Degenerate drawing section loop")
            paths.append(_path(view.xy((v.x, v.z)) for v in vertices) + "Z")
        _tag(
            parent,
            "path",
            d=" ".join(paths),
            fill="url(#hatch)",
            fill_rule="evenodd",
            stroke=INK,
            stroke_width=0.4,
            data_area_mm2=area,
        )
    return total_area


def _arrow(group, tip, tail):
    x, y = tip
    dx, dy = tail[0] - x, tail[1] - y
    span = hypot(dx, dy)
    if span <= 1e-8:
        raise ValueError("Degenerate dimension line")
    ux, uy = dx / span, dy / span
    points = [
        tip,
        (x + 2.9 * ux + 0.48 * uy, y + 2.9 * uy - 0.48 * ux),
        (x + 2.9 * ux - 0.48 * uy, y + 2.9 * uy + 0.48 * ux),
    ]
    _tag(group, "path", d=_path(points) + "Z", fill=BLUE, data_role="arrow")


def _dimension(parent, axis, view, traces, limits, offset, label):
    """Attach extension lines to the nearest projected extrema on the chosen side."""
    horizontal = axis in ("x", "pitch")
    variable = 0 if horizontal else 1
    fixed = 1 - variable
    group = _tag(parent, "g", id=f"dim-{axis}", data_mm=limits[1] - limits[0])
    vertices = [v for line in traces[0] for v in line]
    ends = []
    for target in limits:
        distance = min(abs(v[variable] - target) for v in vertices)
        if distance * view.scale > 0.04:
            raise ValueError(f"Projection does not support dimension {axis}")
        # Choose a genuine contour point within the plotted curve deflection.
        options = [view.xy(v) for v in vertices if abs(v[variable] - target) <= distance + 1e-7]
        start = min(options, key=lambda p: abs(p[fixed] - offset))
        direction = 1 if start[fixed] < offset else -1
        extension = list(start)
        extension[fixed] += 0.9 * direction
        end = list(start)
        end[fixed] = offset + 2 * direction
        _line(group, extension, end, color=BLUE, width=0.2, data_role="extension")
        point = list(start)
        point[fixed] = offset
        ends.append(point)
    a, b = ends
    _line(group, a, b, color=BLUE, data_role="dimension-line")
    span = dist(a, b)
    sign = 1 if b[variable] > a[variable] else -1
    if span < 9:
        for tip, side in ((a, -1), (b, 1)):
            tail = list(tip)
            tail[variable] += side * sign * 4.2
            _line(group, tip, tail, color=BLUE)
            _arrow(group, tip, tail)
    else:
        _arrow(group, a, b)
        _arrow(group, b, a)
    tx = (a[0] + b[0]) / 2
    ty = (a[1] + b[1]) / 2
    if horizontal:
        ty -= 1.7
    else:
        tx -= 1.7
    rotation = f"rotate(-90 {_number(tx)} {_number(ty)})" if not horizontal else "rotate(0)"
    _text(group, tx, ty, label, 3.5, align="middle", color=BLUE, transform=rotation, max_width=56)


def _gdt(parent, shape, front, box, value):
    faces = [
        f
        for f in shape.Faces()
        if f.geomType() == "PLANE" and f.normalAt().z > 1 - 1e-8 and abs(f.Center().z - box.zmax) < 1e-6
    ]
    if len(faces) != 1:
        raise ValueError("Flatness requires a unique planar upper face at maximum Z")
    group = _tag(parent, "g", id="flatness", data_surface="+Z")
    b = geometry_bounds(faces[0])
    x, y = front.xy(((b.xmin + b.xmax) / 2, box.zmax))
    left = x - 14
    _line(group, (x, y), (x, y - 7), color=BLUE)
    _arrow(group, (x, y), (x, y - 7))
    _tag(
        group, "rect", x=left, y=y - 14, width=28, height=7, stroke=BLUE, stroke_width=0.3, fill="white"
    )
    _line(group, (left + 8, y - 14), (left + 8, y - 7), color=BLUE)
    _tag(
        group,
        "path",
        d=_path([(left + 1.2, y - 9), (left + 3, y - 12), (left + 6.8, y - 12), (left + 5, y - 9)])
        + "Z",
        stroke=BLUE,
        stroke_width=0.35,
        fill="none",
    )
    _text(group, left + 18, y - 9.3, _number(value), 3.3, align="middle", color=BLUE, max_width=18)


def _sheet(paper):
    w, h = PAPER[paper]
    # Layout coordinates are A3 millimetres. The page transforms once for A2/A4.
    root = ET.Element(
        "svg",
        xmlns="http://www.w3.org/2000/svg",
        width=f"{w}mm",
        height=f"{h}mm",
        viewBox=f"0 0 {w} {h}",
    )
    factor = w / 420
    defs = _tag(root, "defs")
    hatch = _tag(
        defs,
        "pattern",
        id="hatch",
        patternUnits="userSpaceOnUse",
        width=2.6,
        height=2.6,
        patternTransform="rotate(45)",
    )
    _line(hatch, (0, 0), (0, 2.6), color=MUTED, width=0.5)
    _tag(root, "rect", width=w, height=h, fill="white")
    page = _tag(
        root,
        "g",
        transform=f"translate(0 {_number((h - 297 * factor) / 2)}) scale({_number(factor)})",
        font_family="Arial, Helvetica, sans-serif",
    )
    _tag(page, "rect", x=9, y=9, width=402, height=279, stroke=INK, stroke_width=0.55, fill="white")
    return root, page, defs, factor


def _caption(page, identifier, x, y, title, subtitle):
    group = _tag(page, "g", id=identifier)
    _text(group, x, y, title, 3.35, bold=True)
    _text(group, x, y + 5.5, subtitle, 2.75, color=MUTED)
    return group


def _title(page, plan, options, scale):
    title = _tag(page, "g", id="title-block")
    _line(title, (9, 256), (411, 256), width=0.5)
    _line(title, (9, 273), (411, 273))
    for x in (104, 252, 319, 360):
        _line(title, (x, 256), (x, 288))
    cells = [
        (15, "OpenCAD-MCP", "DESIGN REVIEW", 82),
        (110, plan.name, "PART / ASSEMBLY", 134),
        (258, options.paper + "   /   1 of 1", "SHEET", 55),
        (325, _ratio(scale), "SCALE", 29),
        (366, options.revision, "REVISION", 38),
    ]
    for x, value, key, limit in cells:
        _text(title, x, 261, key, 2.55, color=MUTED)
        _text(title, x, 269, value, 5.1, bold=True, max_width=limit)
    for x, key, value, limit in [
        (15, "PROJECTION", "THIRD ANGLE", 84),
        (110, "MATERIAL", plan.material.name, 135),
        (258, "DIMENSIONS", "mm", 55),
        (325, "SOURCE", "CAD-IR " + plan.version, 29),
        (366, "STATUS", "REFERENCE", 38),
    ]:
        _text(title, x, 278, key, 2.55, color=MUTED)
        _text(title, x, 284, value, 3.55, bold=True, max_width=limit)


def _bores(shape, box):
    result = []
    for _, diameter, length, x, y, z, a, b, c in _holes({"model": shape}):
        if (
            abs(x - a) < 1e-7
            and abs(y - b) < 1e-7
            and isclose(max(c, z), box.zmax, abs_tol=1e-6, rel_tol=0)
        ):
            result.append((x, y, diameter, length))
    return sorted(result, key=lambda row: (-row[1], row[0]))


def _schedule(group, holes, number, section, area):
    columns = (311, 331, 352, 372, 396)
    for x, name in zip(columns, ("ID", "X", "Y", "Ø", "LENGTH")):
        _text(group, x, 176, name, 2.8, color=MUTED, bold=True, align="middle")
    _line(group, (303, 179), (404, 179))
    for i, row in enumerate(holes[:8]):
        y = 185 + 6.5 * i
        for x, entry in zip(columns, [f"H{i + 1}", *[number(n) for n in row]]):
            _text(group, x, y, entry, 3, align="middle", max_width=17)
        _line(group, (303, y + 2), (404, y + 2), color=RULE, width=0.16)
    if not holes:
        _text(group, 303, 187, "No complete upper cylindrical bores", 3, color=MUTED)
    if len(holes) > 8:
        _text(
            group, 303, 239, f"Showing 8 of {len(holes)}. See DXF package bore table.", 2.85, color=BLUE
        )
    _text(
        group,
        303,
        246,
        f"A–A     Y = {number(section)} mm     /     {number(area)} mm²",
        2.95,
        max_width=100,
    )


def _detail(group, defs, top, lines, detail, hole, diameter):
    cx, cy = top.xy(detail.center)
    r = detail.radius * top.scale
    x, y = 352, 82
    radius = r * detail.magnification
    # Source circle and target circle share the same world centre.
    _tag(
        group,
        "circle",
        cx=cx,
        cy=cy,
        r=r,
        fill="none",
        stroke=BLUE,
        stroke_width=0.3,
        stroke_dasharray="2 1",
        id="detail-source",
    )
    side = 1 if cx < 75 else -1
    endpoint = (cx + side * r * 0.707, cy - r * 0.707)
    label = (endpoint[0] + side * 5, endpoint[1] - 5)
    _line(group, endpoint, label, color=BLUE)
    _text(group, label[0] + side * 2, label[1], "B", 3.9, bold=True, color=BLUE, align="middle")
    clip = _tag(defs, "clipPath", id="detail-clip", clipPathUnits="userSpaceOnUse")
    _tag(clip, "circle", cx=x, cy=y, r=radius)
    target = _tag(group, "g", clip_path="url(#detail-clip)", id="detail-geometry")
    magnified = View(x, y, *detail.center, top.scale * detail.magnification)
    magnified.plot(target, lines)
    _tag(
        group,
        "circle",
        cx=x,
        cy=y,
        r=radius,
        stroke=BLUE,
        stroke_width=0.3,
        fill="none",
        id="detail-target",
    )
    if hole is not None:
        diameter_group = _tag(group, "g", id="dim-diameter", data_mm=hole[2])
        rr = hole[2] * magnified.scale / 2
        _line(
            diameter_group,
            (x, y - rr - 1.8),
            (x, y + rr + 1.8),
            color=MUTED,
            width=0.18,
            stroke_dasharray="4 1 1 1",
        )
        a = (x - rr, y)
        b = (x + rr, y)
        _line(diameter_group, a, b, color=BLUE)
        if rr >= 4:
            _arrow(diameter_group, a, b)
            _arrow(diameter_group, b, a)
        else:
            for p, sign in [(a, -1), (b, 1)]:
                tail = (p[0] + sign * 4, p[1])
                _arrow(diameter_group, p, tail)
                _line(diameter_group, p, tail, color=BLUE)
        _text(
            diameter_group,
            x,
            y + radius + 7,
            diameter,
            3.8,
            align="middle",
            bold=True,
            color=BLUE,
            max_width=82,
        )
    _text(
        group,
        x,
        141,
        f"X {_number(detail.center[0])}   Y {_number(detail.center[1])}   R {_number(detail.radius)}",
        2.8,
        align="middle",
        color=MUTED,
        max_width=102,
    )


def drawing(shape: cq.Shape, plan: Plan, path: Path) -> None:
    """Write one scaled landscape sheet. All design options live in manufacturing.drawing."""
    cfg = DrawingOptions.model_validate(plan.resolved().manufacturing.get("drawing", {}))
    if not shape.Solids() or not shape.isValid():
        raise ValueError("Engineering drawing requires valid solid geometry")
    box = geometry_bounds(shape)
    center = box.center
    y = cfg.section_y if cfg.section_y is not None else center.y
    cuts = _section(shape, box, y)
    holes = _bores(shape, box)
    root, page, defs, factor = _sheet(cfg.paper)

    def number(value):
        value = round(value, cfg.decimals)
        if value == 0:
            value = 0.0
        return f"{value:.{cfg.decimals}f}"

    def dimension(axis, value):
        tol = cfg.tolerances.get(axis)
        if tol is not None:
            if tol >= value:
                raise ValueError("Drawing tolerance must be smaller than nominal size")
            if abs(round(value, cfg.decimals) - value) > min(1e-5, tol / 10):
                raise ValueError("Increase drawing decimals for the specified tolerance")
            return number(value) + " ±" + _number(tol)
        if float(number(value)) <= 0:
            raise ValueError("Increase drawing decimals to avoid a zero dimension")
        return number(value)

    projected = _project(shape, (0, 0, 1), (1, 0, 0), cfg.hidden)
    if cfg.detail:
        detail = cfg.detail
    elif holes and holes[0][2] < 0.55 * min(box.xlen, box.ylen):
        x0, y0, d, _ = holes[0]
        detail = Detail(center=[x0, y0], radius=max(0.85 * d, 0.1 * min(box.xlen, box.ylen)))
    else:
        # An actual visible point prevents blank magnifiers on hollow models.
        v = max(
            (
                p
                for edge in projected[0]
                for p in (edge.startPoint(), edge.endPoint(), edge.positionAt(0.5))
            ),
            key=lambda p: p.x + p.y,
        )
        detail = Detail(center=[v.x, v.y], radius=0.12 * min(box.xlen, box.ylen))
    dx, dy = detail.center
    if not (box.xmin - 1e-7 <= dx <= box.xmax + 1e-7 and box.ymin - 1e-7 <= dy <= box.ymax + 1e-7):
        raise ValueError("Detail centre must lie within top projection bounds")
    vertex = cq.Vertex.makeVertex(dx, dy, 0)
    if not any(e.distance(vertex) < detail.radius - 1e-7 for e in projected[0]):
        raise ValueError("Detail contains no visible top edge")
    hole = next(
        (h for h in holes if dist(h[:2], detail.center) < 1e-6 and h[2] / 2 < detail.radius), None
    )
    if hole is None and "diameter" in cfg.tolerances:
        raise ValueError("Diameter tolerance requires a bore-centred detail showing the full rim")
    # Sheet coordinates use A3 as the layout frame. All projections share
    # one physical drawing scale, including the section, except the detail.
    maximum = min(
        108 / box.xlen,
        88 / box.ylen,
        60 / box.zlen,
        44 / (detail.radius * detail.magnification),
        60 / (abs(dx - center.x) + detail.radius),
        51 / (abs(dy - center.y) + detail.radius),
    )
    if cfg.scale is not None:
        s = cfg.scale / factor
        if s > maximum + 1e-9:
            raise ValueError("Drawing scale is too large for the selected paper and detail")
    else:
        scales = [
            step * 10**power for power in range(-5, 4) for step in (1, 1.25, 1.5, 2, 2.5, 4, 5, 2 / 3)
        ]
        s = max((v / factor for v in scales if v / factor <= maximum + 1e-9), default=0)
    if cfg.detail is None and s > 0:
        detail.magnification = min(100, max(2, int(42 / (detail.radius * s))))
    if s <= 0 or detail.radius * detail.magnification * s < 2:
        raise ValueError("Drawing does not fit. Adjust scale, paper or detail magnification")

    # Reuse the top curves in the enlargement at the finer plot tolerance.
    def traces(pair, zoom=1.0):
        return [_trace(edges, 0.01 / (s * zoom)) for edges in pair]

    top_lines = traces(projected, detail.magnification)
    front_lines = traces(_project(shape, (0, -1, 0), (1, 0, 0), cfg.hidden))
    right_lines = traces(_project(shape, (1, 0, 0), (0, 1, 0), cfg.hidden))
    if cfg.hidden:
        # OCCT may classify one silhouette as the periodic cylinder seam.
        # Restore the two generators of each complete vertical bore. Visible
        # boundaries are drawn over this layer and always take precedence.
        for x0, y0, diameter, depth in holes:
            for value, traces_pair in ((x0, front_lines), (y0, right_lines)):
                for side in (-1, 1):
                    position = value + side * diameter / 2
                    traces_pair[1].append([(position, box.zmax - depth), (position, box.zmax)])
    top = View(77, 84, center.x, center.y, s)
    front = View(77, 202, center.x, center.z, s)
    right = View(218, 202, center.y, center.z, s)
    cut = View(223, 84, center.x, center.z, s)

    _line(page, (15, 149), (405, 149), color=RULE, width=0.2)
    _line(page, (155, 15), (155, 250), color=RULE, width=0.2)
    _line(page, (295, 15), (295, 250), color=RULE, width=0.2)
    tg = _caption(page, "top", 16, 19, "TOP", "X / Y")
    fg = _caption(page, "front", 16, 159, "FRONT", "X / Z")
    rg = _caption(page, "right", 162, 159, "RIGHT", "Y / Z")
    sg = _caption(page, "section", 162, 19, "SECTION A–A", f"Y = {number(y)} mm   /   Looking along +Y")
    dg = _caption(
        page, "detail", 302, 19, "DETAIL B", _ratio(s * factor * detail.magnification) + "   /   TOP"
    )
    hg = _caption(page, "bores", 302, 159, "UPPER BORES", "World X, Y   /   Cylindrical segments in mm")
    top.plot(tg, top_lines)
    front.plot(fg, front_lines)
    right.plot(rg, right_lines)
    cut_area = _hatch(sg, cut, cuts)
    _schedule(hg, holes, number, y, cut_area)
    for i, (x0, y0, d, _) in enumerate(holes[:8]):
        px, py = top.xy((x0, y0))
        mark = d * s / 2 + 1.5
        for a, b in [((px - mark, py), (px + mark, py)), ((px, py - mark), (px, py + mark))]:
            _line(tg, a, b, color=MUTED, width=0.16, stroke_dasharray="4 1 0.7 1")
        if dist((x0, y0), detail.center) < 1e-6:
            mark = max(mark, detail.radius * s + 1)
        _text(tg, px, py + mark + 3.2, f"H{i + 1}", 2.7, color=BLUE, align="middle")
    # A-A: section-direction arrows stay outside the measured envelope.
    cy = top.xy((center.x, y))[1]
    left = top.cx - box.xlen * s / 2 - 6
    right_end = top.cx + box.xlen * s / 2 + 6
    _line(
        tg,
        (left, cy),
        (right_end, cy),
        color=BLUE,
        width=0.25,
        stroke_dasharray="8 1.5 1.5 1.5",
        id="cut-plane",
    )
    for px in (left, right_end):
        _line(tg, (px, cy + 3), (px, cy - 4), color=BLUE)
        _arrow(tg, (px, cy - 4), (px, cy + 3))
        _text(tg, px, cy - 6, "A", 3.5, bold=True, color=BLUE, align="middle")
    _detail(dg, defs, top, top_lines, detail, hole, "Ø" + dimension("diameter", hole[2]) if hole else "")
    _dimension(
        fg,
        "x",
        front,
        front_lines,
        (box.xmin, box.xmax),
        front.cy + box.zlen * s / 2 + 11,
        dimension("x", box.xlen),
    )
    _dimension(
        tg,
        "y",
        top,
        top_lines,
        (box.ymin, box.ymax),
        top.cx + box.xlen * s / 2 + 17,
        dimension("y", box.ylen),
    )
    _dimension(
        rg,
        "z",
        right,
        right_lines,
        (box.zmin, box.zmax),
        right.cx + box.ylen * s / 2 + 12,
        dimension("z", box.zlen),
    )
    if "pitch" in cfg.tolerances:
        if len(holes) != 2 or abs(holes[0][1] - holes[1][1]) > 1e-7:
            raise ValueError("Pitch requires exactly two upper bores on the same Y coordinate")
        centres = sorted((h[0], h[1]) for h in holes)
        limits = (centres[0][0], centres[1][0])
        _dimension(
            tg,
            "pitch",
            top,
            [[centres]],
            limits,
            top.cy - box.ylen * s / 2 - 8,
            dimension("pitch", limits[1] - limits[0]),
        )
    if cfg.gdt:
        _gdt(fg, shape, front, box, cfg.gdt.value)
    _title(page, plan, cfg, s * factor)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
