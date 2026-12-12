"""Conservative B-Rep reports and two-bend developments for DXF packages."""

import csv
import math
from collections import defaultdict
from pathlib import Path

import cadquery as cq
import ezdxf
from OCP.BRepAdaptor import BRepAdaptor_Surface

from .engine import Model
from .ir import Plan
from .mechanics import catalog, sheet_blanks


def _near(x, y):
    return math.isclose(x, y, abs_tol=1e-7, rel_tol=1e-9)


def _number(x):
    return round(x, 9) or 0


def _write(path, header, rows):
    with path.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(header)
        writer.writerows(rows)


def _cylinder(face):
    """Only complete analytic cylindrical walls with two full circular rims."""
    if face.geomType() != "CYLINDER":
        return None
    u0, u1, v0, v1 = face.uvBounds()
    if not _near(u1 - u0, math.tau) or face.innerWires():
        return None
    edges = face.Edges()
    rims = [e for e in edges if e.geomType() == "CIRCLE" and e.IsClosed()]
    if len(edges) != 3 or len(rims) != 2:
        return None
    radius = BRepAdaptor_Surface(face.wrapped).Cylinder().Radius()
    a, b = (e.arcCenter() for e in rims)
    length = (a - b).Length
    if not _near(length, v1 - v0) or not _near(face.Area(), math.tau * radius * length):
        return None
    normal, point = face.normalAt((u0 + u1) / 2, (v0 + v1) / 2)
    inward = normal.dot(point - (a + b) * 0.5) < 0
    # Canonicalize endpoint order, including cylinders rotated onto an axis.
    first, last = sorted(tuple(map(_number, v.toTuple())) for v in (a, b))
    return inward, 2 * radius, length, first, last


def _holes(parts):
    for key, shape in sorted(parts.items()):
        rows = []
        for solid in shape.Solids():
            for face in solid.Faces():
                data = _cylinder(face)
                if data and data[0]:
                    _, diameter, length, start, end = data
                    rows.append((_number(diameter), _number(length), *start, *end))
        for row in sorted(rows):
            yield (key, *row)


def _source(features, key):
    """Trace through rigid instances and named assemblies, stopping at topology edits."""
    path = iter(key.split("."))
    node = features[next(path)]
    while node.op in ("instance", "assembly", "rotate", "translate", "mirror"):
        if node.op == "assembly":
            member = next(path, None)
            if member not in node.inputs:
                return None
            node = features[member]
        else:
            node = features[node.inputs[0]]
    if node.op == "mechanical":
        return node.args
    return None


def _slots(cover):
    """Project actual slot arcs from a web face onto its local unbent plane."""
    webs = [f for f in cover.Faces() if f.geomType() == "PLANE" and len(f.innerWires()) == 6]
    if len(webs) != 2:
        raise ValueError("Expected two vented enclosure web faces")
    # Either web has the same six through cuts, symmetric about both midlines.
    web = webs[0]
    origin = web.outerWire().Center()
    axis = None
    slots = []
    for wire in web.innerWires():
        arcs = [e for e in wire.Edges() if e.geomType() == "CIRCLE"]
        if len(arcs) != 2 or len(wire.Edges()) != 4:
            raise ValueError("Unexpected vent outline")
        a, b = (e.arcCenter() for e in arcs)
        r = arcs[0].radius()
        if not all(_near(e.Length(), math.pi * r) and _near(e.radius(), r) for e in arcs):
            raise ValueError("Expected semicircular vent ends")
        if axis is None:
            axis = (b - a).normalized()
        if not _near(abs((b - a).dot(axis)), (b - a).Length):
            raise ValueError("Nonparallel vents")
        delta = (a + b) * 0.5 - origin
        slots.append((delta.dot(axis), delta.dot(web.normalAt().cross(axis)), (b - a).Length / 2, r))
    return sorted(slots, key=lambda s: s[1])


def _sheets(directory, items, k):
    if type(k) not in (float, int) or not 0 < k < 1:
        raise ValueError("sheet_k_factor must lie strictly between zero and one")
    doc = ezdxf.new("R2010", units=ezdxf.units.MM)
    doc.layers.add("CUT", color=7)
    doc.layers.add("BEND", color=1)
    space = doc.modelspace()
    rows = []
    offset = 0
    defaults = catalog()["sheet_enclosure"]["defaults"]
    for name, shape, overrides in items:
        params = defaults | overrides
        role = name.rsplit(".", 1)[-1]
        dims = sheet_blanks(**params, k=k)[role]
        end = offset + dims["length"]
        span = dims["span"]
        space.add_lwpolyline(
            [(offset, 0), (end, 0), (end, span), (offset, span)], close=True, dxfattribs={"layer": "CUT"}
        )
        bends = [offset + x for x in dims["bends"]]
        for x in bends:
            space.add_line((x, 0), (x, span), dxfattribs={"layer": "BEND"})
        slots = _slots(shape) if role == "cover" else []
        # The K=0.5 neutral sheet conserves volume for these constant-radius
        # bends. A mismatch signals stale parameters or unsupported trimming.
        mid = sheet_blanks(**params, k=0.5)[role]
        openings = sum(4 * h * r + math.pi * r * r for _, _, h, r in slots)
        if not _near((mid["length"] * span - openings) * params["thickness"], shape.Volume()):
            raise ValueError(f"Folded volume does not match blank for {name}")
        for dx, dy, h, r in slots:
            x, y = offset + dims["length"] / 2 + dx, span / 2 + dy
            # Bulge 1 is a semicircle, preserving exact arc geometry in DXF.
            space.add_lwpolyline(
                [(x - h, y - r, 0), (x + h, y - r, 1), (x + h, y + r, 0), (x - h, y + r, 1)],
                format="xyb",
                close=True,
                dxfattribs={"layer": "CUT"},
            )
        rows.append(
            (name, params["thickness"], params["radius"], k, offset, dims["length"], span, *bends)
        )
        offset = end + 10
    with (directory / "sheets.dxf").open("x", encoding=doc.output_encoding) as stream:
        doc.write(stream)
    _write(
        directory / "sheet_blanks.csv",
        [
            "component",
            "thickness_mm",
            "inside_radius_mm",
            "k_factor",
            "layout_x_mm",
            "length_mm",
            "span_mm",
            "bend1_x_mm",
            "bend2_x_mm",
        ],
        rows,
    )


def _rect_size(wire):
    edges = wire.Edges()
    if len(edges) != 4 or any(e.geomType() != "LINE" for e in edges):
        raise ValueError("Expected rectangular tube end")
    short, other, long, opposite = sorted(e.Length() for e in edges)
    if not (
        _near(short, other)
        and _near(long, opposite)
        and _near(cq.Face.makeFromWires(wire).Area(), short * long)
    ):
        raise ValueError("Nonrectangular tube end")
    return short, long


def _stock(shape):
    """Validate straight round or rectangular hollow stock with two square ends."""
    faces = shape.Faces()
    ends = [f for f in faces if f.geomType() == "PLANE" and len(f.innerWires()) == 1]
    if len(shape.Solids()) != 1 or len(ends) != 2:
        raise ValueError("Expected one hollow tube with two annular ends")
    a, b = ends
    axis = b.Center() - a.Center()
    length = axis.Length
    if not _near(a.normalAt().dot(b.normalAt()), -1) or not _near(abs(a.normalAt().dot(axis)), length):
        raise ValueError("Tube ends must be square and concentric")
    if not _near(a.Area(), b.Area()) or not _near(shape.Volume(), length * a.Area()):
        raise ValueError("Tube section is not constant")
    if len(faces) == 4:
        sides = [d for f in faces if (d := _cylinder(f))]
        if len(sides) != 2 or not all(_near(d[2], length) for d in sides):
            raise ValueError("Unsupported round stock")
        outer, inner = sorted(sides)
        if outer[0] or not inner[0] or outer[3:] != inner[3:]:
            raise ValueError("Nonconcentric round stock")
        return "round", _number(outer[1]), "", _number((outer[1] - inner[1]) / 2), _number(length)
    if len(faces) != 10 or any(f.geomType() != "PLANE" for f in faces):
        raise ValueError("Unsupported tube profile")
    dims = []
    for end in ends:
        outside = end.outerWire()
        (inside,) = end.innerWires()
        short, long = _rect_size(outside)
        u, v = _rect_size(inside)
        if not _near((outside.Center() - inside.Center()).Length, 0) or not _near(short - u, long - v):
            raise ValueError("Tube walls must have equal thickness")
        # Require parallel inner/outer flats even for square sections.
        for edge in inside.Edges():
            if not any(_near(abs(edge.tangentAt().dot(e.tangentAt())), 1) for e in outside.Edges()):
                raise ValueError("Skew tube flats")
        dims.append(tuple(map(_number, (long, short, (short - u) / 2))))
    if dims[0] != dims[1] or any(
        abs(f.normalAt().dot(axis)) > 1e-7 for f in faces if not f.innerWires()
    ):
        raise ValueError("Tube side walls must parallel its axis")
    return "rectangular", *dims[0], _number(length)


def _cuts(directory, parts, members, plan):
    # Same escaping policy as the general BOM. Import here to avoid an import cycle.
    from .manufacture import safe_cell

    grouped = defaultdict(list)
    for member in sorted(members):
        material = plan.material_for(member)
        # Keep conflicting or unknown densities separate even for a shared grade label.
        key = (material.name, material.density_kg_m3 or 0.0, _stock(parts[member]))
        grouped[key].append(member)
    rows = [
        (safe_cell(material), *spec, len(names), _number(spec[-1] * len(names)), " ".join(names))
        for (material, _, spec), names in sorted(grouped.items())
    ]
    _write(
        directory / "cut_list.csv",
        [
            "material",
            "section",
            "outer_mm",
            "secondary_mm",
            "wall_mm",
            "length_mm",
            "quantity",
            "total_mm",
            "components",
        ],
        rows,
    )


def fabricate(model: Model, directory: Path) -> None:
    """Append production reports to a fresh, application-owned package directory."""
    plan = model.plan.resolved()
    features = {f.id: f for f in plan.features}
    requested = plan.manufacturing.get("weldment_members", [])
    if (
        not isinstance(requested, list)
        or any(not isinstance(m, str) or m not in model.parts for m in requested)
        or len(set(requested)) != len(requested)
    ):
        raise ValueError("weldment_members must be unique output component names")
    members = set(requested)
    sheets = []
    for name, shape in sorted(model.parts.items()):
        source = _source(features, name)
        if source and source["kind"] == "pipe":
            members.add(name)
        if source and source["kind"] == "sheet_enclosure":
            params = source.get("params", {})
            solids = shape.Solids()
            if len(solids) == 1 and name.endswith((".tray", ".cover")):
                sheets.append((name, shape, params))
            elif len(solids) == 2:
                # rotate/translate/mirror of an entire enclosure can collapse
                # its two named components into one compound.
                (cover,) = [s for s in solids if any(len(f.innerWires()) == 6 for f in s.Faces())]
                (tray,) = [s for s in solids if s is not cover]
                sheets.extend([(name + ".cover", cover, params), (name + ".tray", tray, params)])
            else:
                raise ValueError("Unexpected enclosure structure")
    if members:
        _cuts(directory, model.parts, members, plan)
    if sheets:
        _sheets(directory, sheets, plan.manufacturing.get("sheet_k_factor", 0.42))
    _write(
        directory / "holes.csv",
        [
            "component",
            "diameter_mm",
            "segment_length_mm",
            "x1_mm",
            "y1_mm",
            "z1_mm",
            "x2_mm",
            "y2_mm",
            "z2_mm",
        ],
        _holes(model.parts),
    )


def rectangular_frame(width=600, height=400, side=30, depth=20, wall=2) -> Plan:
    """Editable rectangular tube frame. Vertical posts run the full outside height."""
    if not all(type(v) in (float, int) and math.isfinite(v) for v in (width, height, side, depth, wall)):
        raise ValueError("Finite numeric frame dimensions required")
    if not (0 < 2 * wall < min(side, depth) and 2 * side < min(width, height)):
        raise ValueError("Tube wall or rails exceed frame dimensions")
    features = []

    def add(name, op, inputs=(), **args):
        features.append({"id": name, "op": op, "inputs": list(inputs), "args": args})

    for name, length in [("post", "height"), ("rail", "width-2*side")]:
        add(name + "Stock", "box", length="=" + length, width="=side", height="=depth")
        add(
            name + "Core",
            "box",
            length="=" + length + "+2*wall",
            width="=side-2*wall",
            height="=depth-2*wall",
        )
        add(name + "Void", "translate", [name + "Core"], offset=["=-wall", "=wall", "=wall"])
        add(name, "cut", [name + "Stock", name + "Void"])
    add("left", "instance", ["post"], angle=90, offset=["=side", 0, 0])
    add("right", "instance", ["post"], angle=90, offset=["=width", 0, 0])
    add("lower", "instance", ["rail"], offset=["=side", 0, 0])
    add("upper", "instance", ["rail"], offset=["=side", "=height-side", 0])
    members = ["left", "right", "lower", "upper"]
    add("frame", "assembly", members)
    return Plan.model_validate(
        {
            "name": "TubeFrame",
            "parameters": {"width": width, "height": height, "side": side, "depth": depth, "wall": wall},
            "features": features,
            "manufacturing": {"weldment_members": ["frame." + m for m in members]},
            "assumptions": ["Square ends and corners, zero fit-up gap, no weld beads or saw kerf."],
            "exports": ["step", "dxf"],
        }
    )
