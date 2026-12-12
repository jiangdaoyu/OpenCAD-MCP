"""Exact CAD operations. Only registered functions can be invoked by a plan."""

import inspect
import math

import cadquery as cq
from cadquery.occ_impl.shapes import sortWiresByBuildOrder
from OCP.BRepOffsetAPI import BRepOffsetAPI_DraftAngle
from OCP.gp import gp_Dir, gp_Pln, gp_Pnt

from .sketch import sketch

REGISTRY = {}
Z = (0, 0, 1)
ORIGIN = (0, 0, 0)


def op(fn):
    REGISTRY[fn.__name__] = fn
    return fn


def only(items):
    if len(items) != 1:
        raise ValueError(f"selection expected one result, got {len(items)}")
    return items[0]


def select(
    shape, entity, *, geometry=None, parallel=None, normal=None, extreme=None, near=None, all=False
):
    """Filter by analytic type, direction, extremal centroid and proximity, rejecting ambiguous picks."""
    seq = {"face": shape.Faces, "edge": shape.Edges, "vertex": shape.Vertices}[entity]()
    if geometry:
        seq = [s for s in seq if s.geomType() == geometry.upper()]
    if parallel is not None:
        axis = cq.Vector(*parallel).normalized()
        seq = [s for s in seq if s.geomType() == "LINE" and abs(s.tangentAt().dot(axis)) > 1 - 1e-8]
    if normal is not None:
        axis = cq.Vector(*normal).normalized()
        seq = [s for s in seq if s.geomType() == "PLANE" and s.normalAt().dot(axis) > 1 - 1e-8]

    def nearest(score):
        threshold = min(map(score, seq))
        return [s for s in seq if score(s) <= threshold + 1e-7]

    if seq and extreme is not None:
        if extreme not in ("+x", "-x", "+y", "-y", "+z", "-z"):
            raise ValueError("invalid axis")
        factor = 1 if extreme[0] == "-" else -1
        seq = nearest(lambda s: factor * getattr(s.Center(), extreme[1]))
    if seq and near is not None:
        p = cq.Vertex.makeVertex(*near)
        seq = nearest(lambda s: s.distance(p))
    if not seq:
        raise ValueError(f"empty {entity} selection")
    return seq if all else [only(seq)]


def profile(s):
    wires = s.Wires()
    if not wires or not all(w.IsClosed() for w in wires):
        raise ValueError("profile must be closed")
    # The wire builder does not guarantee contour order. A containing planar
    # boundary encloses the bounds of every strictly internal loop.
    wires.sort(key=lambda wire: wire.BoundingBox().DiagonalLength, reverse=True)
    outer, *holes = only(sortWiresByBuildOrder(wires))
    if len(holes) + 1 != len(wires) or not cq.Face.makeFromWires(outer, holes).isValid():
        raise ValueError("invalid sketch profile")
    return outer, holes


op(sketch)


@op
def box(length, width, height):
    if min(length, width, height) <= 0:
        raise ValueError("positive box dimensions required")
    return cq.Solid.makeBox(length, width, height)


@op
def cylinder(radius, height):
    if min(radius, height) <= 0:
        raise ValueError("positive cylinder dimensions required")
    return cq.Solid.makeCylinder(radius, height)


@op
def sphere(radius):
    if radius <= 0:
        raise ValueError("positive radius required")
    return cq.Solid.makeSphere(radius, angleDegrees1=-90)


@op
def cone(r1, r2, height):
    if min(r1, r2) < 0 or height <= 0:
        raise ValueError("invalid cone dimensions")
    return cq.Solid.makeCone(r1, r2, height)


@op
def translate(s, /, offset):
    return s.translate(offset)


@op
def rotate(s, /, angle, axis=Z, origin=ORIGIN):
    return s.rotate(origin, cq.Vector(*origin) + cq.Vector(*axis), angle)


@op
def mirror(s, /, plane="YZ", origin=ORIGIN):
    return s.mirror(tuple(plane) if isinstance(plane, list) else plane, tuple(origin))


@op
def pattern(s, /, count, offset=None, angle=None, axis=Z, origin=ORIGIN):
    if int(count) != count or not 1 <= count <= 128 or (angle is None) == (offset is None):
        raise ValueError("pattern requires count 1..128 and one step, offset or angle")
    if len(s.Edges()) * count > 50000 or len(s.Solids()) * count > 2048:
        raise ValueError("pattern exceeds geometry budget")
    return cq.Compound.makeCompound(
        [
            rotate(s, angle * i, axis, origin)
            if angle is not None
            else translate(s, cq.Vector(*offset) * i)
            for i in range(int(count))
        ]
    )


@op
def cut(s, tool, /):
    return s.cut(tool)


@op
def fuse(s, tool, /):
    return s.fuse(tool).clean()


@op
def intersect(s, tool, /):
    return s.intersect(tool)


@op
def split(s, tool, /):
    return s.split(tool)


@op
def extrude(s, /, height, direction=None, taper=0):
    outer, holes = profile(s)
    if holes and taper:
        raise ValueError("drafted holes require a separate cut")
    normal = (
        cq.Face.makeFromWires(outer).normalAt()
        if direction is None
        else cq.Vector(*direction).normalized()
    )
    return cq.Solid.extrudeLinear(outer, holes, normal * height, taper)


@op
def rib(body, profile_shape, /, height, direction=Z):
    part = extrude(profile_shape, height, direction)
    result = fuse(body, part)
    only(result.Solids())
    return result


@op
def revolve(s, /, start, end, angle=360):
    return cq.Solid.revolve(*profile(s), angle, tuple(start), tuple(end))


@op
def path(points, spline=False):
    if not 2 <= len(points) <= 512:
        raise ValueError("expected 2..512 points")
    if spline:
        return cq.Wire.assembleEdges([cq.Edge.makeSpline([cq.Vector(*p) for p in points])])
    return cq.Wire.makePolygon(points)


@op
def sweep(s, rail, /, frenet=False):
    return cq.Solid.sweep(*profile(s), only(rail.Wires()), isFrenet=frenet)


@op
def loft(*sections, ruled=False):
    if len(sections) < 2:
        raise ValueError("loft requires two sections")
    return cq.Solid.makeLoft([only(s.Wires()) for s in sections], ruled)


@op
def guided_loft(rail, guide, /, *sections):
    if len(sections) < 2:
        raise ValueError("guided loft requires a spine, guide and sections")
    return cq.Solid.sweep_multi(
        [only(s.Wires()) for s in sections], only(rail.Wires()), mode=only(guide.Wires())
    )


@op
def fillet(s, /, radius, selector):
    body = only(s.Solids())
    return body.fillet(radius, select(body, "edge", **selector))


@op
def chamfer(s, /, length, selector, length2=None):
    body = only(s.Solids())
    return body.chamfer(length, length2, select(body, "edge", **selector))


@op
def shell(s, /, thickness, selector):
    body = only(s.Solids())
    return body.hollow(select(body, "face", **selector), thickness)


@op
def draft(s, /, selector, angle, axis=Z, origin=ORIGIN):
    maker = BRepOffsetAPI_DraftAngle(s.wrapped)
    direction = gp_Dir(*axis)
    for f in select(s, "face", **selector):
        maker.Add(f.wrapped, direction, math.radians(angle), gp_Pln(gp_Pnt(*origin), direction))
        if not maker.AddDone():
            raise ValueError("invalid draft face")
    maker.Build()
    if not maker.IsDone():
        raise ValueError("draft failed")
    return cq.Shape.cast(maker.Shape())


@op
def face(s, /, selector):
    return only(select(s, "face", **selector))


@op
def project(s, target, /, direction=Z):
    return only(s.Wires()).project(only(target.Faces()), direction)


@op
def surface(grid, tolerance=0.001):
    if (
        not 2 <= len(grid) <= 64
        or not 2 <= len(grid[0]) <= 64
        or any(len(row) != len(grid[0]) for row in grid)
    ):
        raise ValueError("expected rectangular point grid, 2..64 per side")
    return cq.Face.makeSplineApprox([[cq.Vector(*p) for p in row] for row in grid], tol=tolerance)


@op
def nurbs(s, /):
    return s.toNURBS()


@op
def ruled(a, b, /):
    return cq.Face.makeRuledSurface(only(a.Wires()), only(b.Wires()))


@op
def trim(s, /, bounds):
    return only(s.Faces()).trim(*bounds)


@op
def thicken(s, /, thickness):
    return only(s.Faces()).thicken(thickness)


@op
def offset(s, /, distance):
    from OCP.BRepOffsetAPI import BRepOffsetAPI_MakeOffsetShape

    maker = BRepOffsetAPI_MakeOffsetShape()
    maker.PerformBySimple(s.wrapped, distance)
    if not maker.IsDone():
        raise ValueError("offset failed")
    return cq.Shape.cast(maker.Shape())


@op
def sew(*faces):
    return cq.Shell.makeShell([face for s in faces for face in s.Faces()])


@op
def solidify(shell, /):
    return cq.Solid.makeSolid(only(shell.Shells()))


def operations():
    return {k: str(inspect.signature(fn)) for k, fn in REGISTRY.items()} | {
        "mechanical": "(kind, params={})",
        "assembly": "(*members)",
        "instance": "(source, /, offset, angle=0, axis=(0,0,1), origin=(0,0,0))",
    }
