"""Exact geometry queries, with explicit scope for sampled measurements."""

import math
from itertools import combinations

import cadquery as cq
from OCP.BRepAdaptor import BRepAdaptor_Surface
from OCP.BRepGProp import BRepGProp
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

from .features import only, select


def compound(parts):
    if not parts:
        raise ValueError("no components")
    return cq.Compound.makeCompound(list(parts.values()))


def volume_properties(shape):
    """Adaptive integration on exact faces, excluding loose faces and open shells."""
    props = GProp_GProps()
    BRepGProp.VolumeProperties_s(shape.wrapped, props, 1e-9, True, False)
    return props


def surface_area(shape):
    props = GProp_GProps()
    BRepGProp.SurfaceProperties_s(shape.wrapped, props, 1e-9)
    return props.Mass()


def metrics(s, density=None):
    box = s.BoundingBox()
    solids = s.Solids()
    props = volume_properties(s) if solids else None
    volume = props.Mass() if solids else 0.0
    if solids and not volume > 0:
        raise ValueError("invalid closed solid volume")
    inertia = None
    if solids:
        matrix = props.MatrixOfInertia()
        inertia = [[matrix.Value(i, j) for j in range(1, 4)] for i in range(1, 4)]
    return dict(
        x=box.xlen,
        y=box.ylen,
        z=box.zlen,
        bounds=[[box.xmin, box.ymin, box.zmin], [box.xmax, box.ymax, box.zmax]],
        area=surface_area(s),
        volume=volume,
        solids=len(solids),
        faces=len(s.Faces()),
        valid=s.isValid(),
        center=list(props.CentreOfMass().Coord() if solids else s.Center().toTuple()),
        mass=volume * density * 1e-9 if density else None,
        inertia_mm5=inertia,
        inertia_kg_mm2=[[v * density * 1e-9 for v in row] for row in inertia]
        if density and inertia
        else None,
    )


def measure(shape, check):
    if check.metric == "edge_length":
        return only(select(shape, "edge", **check.selector)).Length()
    face = only(select(shape, "face", **check.selector))
    if check.metric == "face_area":
        return surface_area(face)
    if check.metric == "face_distance":
        return face.distance(only(select(shape, "face", **check.second)))
    if check.metric == "diameter":
        if face.geomType() != "CYLINDER":
            raise ValueError("diameter requires a cylindrical face")
        return BRepAdaptor_Surface(face.wrapped).Cylinder().Radius() * 2
    chord = probe(shape, check.selector)["inward_chord_mm"]
    if chord is None:
        raise ValueError("no inward chord for this face")
    return chord


def inspect_parts(parts, plan):
    density = plan.material.density_kg_m3
    items = {k: metrics(s, density) for k, s in parts.items()}
    total = next(iter(items.values())) if len(parts) == 1 else metrics(compound(parts), density)
    report = dict(total=total, components=items, checks=[])
    for c in plan.checks:
        if c.selector is not None:
            value = measure(parts[c.component] if c.component else compound(parts), c)
        else:
            value = (items[c.component] if c.component else total)[c.metric]
        if value is None:
            raise ValueError("mass check requires material density")
        error = abs(value - c.target)
        report["checks"].append(
            c.model_dump() | dict(measured=value, error=error, passed=error <= c.tolerance)
        )
    return report


def interference(parts, clearance=False, threshold=1e-7):
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("invalid interference threshold")
    boxes = {k: v.BoundingBox() for k, v in parts.items()}
    hits = []
    gap = None
    for a, b in combinations(parts, 2):
        x, y = boxes[a], boxes[b]
        left, right = parts[a], parts[b]
        lower = math.sqrt(
            sum(
                max(
                    0,
                    getattr(x, t + "min") - getattr(y, t + "max"),
                    getattr(y, t + "min") - getattr(x, t + "max"),
                )
                ** 2
                for t in "xyz"
            )
        )
        if clearance and (gap is None or lower < gap["mm"]):
            distance = left.distance(right)
            if gap is None or distance < gap["mm"]:
                gap = dict(a=a, b=b, mm=distance)
        if lower > 1e-7:
            continue
        common = left.intersect(right)
        volume = sum(volume_properties(s).Mass() for s in common.Solids())
        if volume > threshold:
            hits.append(dict(a=a, b=b, volume_mm3=volume, center=list(common.Center().toTuple())))
            if clearance:
                gap = dict(a=a, b=b, mm=0.0)
    return dict(interference=hits, min_clearance=gap, threshold_mm3=threshold)


def probe(shape, selector, uv=None):
    """Principal curvatures at one UV, thickness along inward normal to next boundary."""
    face = only(select(shape, "face", **selector))
    u0, u1, v0, v1 = face.uvBounds()
    u, v = uv if uv is not None else ((u0 + u1) / 2, (v0 + v1) / 2)
    p = face.positionAt(u, v)
    if face.distance(cq.Vertex.makeVertex(*p.toTuple())) > 1e-6:
        raise ValueError("UV outside trimmed face, give explicit uv")
    normal = face.normalAt(p)
    props = BRepLProp_SLProps(BRepAdaptor_Surface(face.wrapped), u, v, 2, 1e-8)
    curv = [props.MinCurvature(), props.MaxCurvature()] if props.IsCurvatureDefined() else None
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(shape.wrapped, 1e-7)
    ray.Perform(gp_Lin(gp_Pnt(*p.toTuple()), gp_Dir(*(-normal).toTuple())), 1e-6, 1e12)
    hits = [ray.WParameter(i) for i in range(1, ray.NbPnt() + 1) if ray.WParameter(i) > 1e-6]
    return dict(
        point=p.toTuple(),
        normal=normal.toTuple(),
        principal_curvature_per_mm=curv,
        inward_chord_mm=min(hits) if hits and shape.Solids() else None,
    )


def compare(a, b):
    return {
        k: b["total"][k] - a["total"][k]
        for k in ("x", "y", "z", "volume", "area", "mass", "solids", "faces")
        if a["total"][k] is not None and b["total"][k] is not None
    }


def landmark_changes(before, after):
    """Symmetric point-set distance per matching component. Insensitive to vertex ordering."""
    from scipy.spatial import cKDTree

    def cloud(body):
        return [vertex.Center().toTuple() for vertex in body.Vertices()] + [
            edge.positionAt(0.5).toTuple() for edge in body.Edges() if edge.Length() > 1e-8
        ]

    distances = {}
    for k in sorted(before.keys() & after.keys()):
        left, right = cloud(before[k]), cloud(after[k])
        distances[k] = float(
            max(cKDTree(left).query(right)[0].max(), cKDTree(right).query(left)[0].max())
        )
    return dict(
        landmark_distance_mm=distances,
        added=sorted(after.keys() - before.keys()),
        removed=sorted(before.keys() - after.keys()),
    )
