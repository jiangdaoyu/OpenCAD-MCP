"""Exact geometry queries, with explicit scope for sampled measurements."""

import math
from itertools import combinations

import cadquery as cq
from OCP.Bnd import Bnd_Box
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepGProp import BRepGProp
from OCP.BRepLProp import BRepLProp_SLProps
from OCP.GCPnts import GCPnts_AbscissaPoint
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.GProp import GProp_GProps
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from OCP.TopTools import TopTools_ListOfShape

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


def edge_length(edge):
    """Integrate the trimmed curve with a requested tolerance in model units."""
    length = GCPnts_AbscissaPoint.Length_s(BRepAdaptor_Curve(edge.wrapped), 1e-10)
    if not math.isfinite(length) or length < 0:
        raise ValueError("edge length integration failed")
    return length


def geometry_bounds(shape: cq.Shape) -> cq.BoundBox:
    """Bound the B-Rep, ignoring any cached triangles and their deflection margin."""
    box = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape.wrapped, box, False, False)
    return cq.BoundBox(box)


def metrics(s, density=None):
    box = geometry_bounds(s)
    solids = s.Solids()
    # Keep central moments accurate for small parts placed far from the world origin.
    # A translation leaves the global axis directions and central tensor unchanged.
    # A Location-only move leaves the large underlying coordinates in the integrator.
    offset = box.center if solids and box.center.Length > 100 * box.DiagonalLength else None
    local = s.translate(-offset) if offset is not None else s
    props = volume_properties(local) if solids else None
    volume = props.Mass() if solids else 0.0
    if solids and not volume > 0:
        raise ValueError("invalid closed solid volume")
    inertia = None
    if solids:
        matrix = props.MatrixOfInertia()
        inertia = [[matrix.Value(i, j) for j in range(1, 4)] for i in range(1, 4)]
    center = list(props.CentreOfMass().Coord() if solids else s.Center().toTuple())
    if offset is not None:
        center = [a + b for a, b in zip(center, offset.toTuple())]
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
        center=center,
        mass=volume * density * 1e-9 if density else None,
        inertia_mm5=inertia,
        inertia_kg_mm2=[[v * density * 1e-9 for v in row] for row in inertia]
        if density and inertia
        else None,
    )


def measure(shape, check):
    if check.metric == "edge_length":
        return edge_length(only(select(shape, "edge", **check.selector)))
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


def combine_mass_properties(items):
    """Combine central tensors in global axes about the assembly's mass center."""
    mass = math.fsum(item["mass"] for item in items)
    if not math.isfinite(mass) or mass <= 0:
        raise ValueError("invalid assembly mass")
    origin = items[0]["center"]
    relative = [[v - ref for v, ref in zip(item["center"], origin)] for item in items]
    center = [
        math.fsum(item["mass"] * r[i] for item, r in zip(items, relative)) / mass for i in range(3)
    ]
    offsets = [[v - c for v, c in zip(r, center)] for r in relative]
    tensor = []
    for i in range(3):
        row = []
        for j in range(3):
            # Parallel-axis term m (||r||² I - r rᵀ). Sum perpendicular squares
            # directly on the diagonal to avoid subtracting nearly equal numbers.
            row.append(
                math.fsum(
                    item["inertia_kg_mm2"][i][j]
                    + item["mass"]
                    * (sum(r[k] ** 2 for k in range(3) if k != i) if i == j else -r[i] * r[j])
                    for item, r in zip(items, offsets)
                )
            )
        tensor.append(row)
    return dict(
        mass=mass, mass_center=[v + ref for v, ref in zip(center, origin)], inertia_kg_mm2=tensor
    )


def material_metrics(parts, plan):
    unknown = plan.component_materials.keys() - parts.keys()
    if unknown:
        raise ValueError(f"unknown output component in component_materials: {min(unknown)}")
    items = {}
    for key, shape in parts.items():
        material = plan.material_for(key)
        row = metrics(shape, material.density_kg_m3)
        if not row["solids"]:
            row["mass"] = None
        elif row["mass"] is not None and (not math.isfinite(row["mass"]) or row["mass"] <= 0):
            raise ValueError(f"invalid mass for {key}")
        row["material"] = material.model_dump(mode="json")
        row["mass_center"] = row["center"].copy() if row["mass"] is not None else None
        items[key] = row
    if len(items) == 1:
        total = next(iter(items.values())).copy()
        del total["material"]
    else:
        total = metrics(compound(parts))
    missing = [key for key, row in items.items() if row["material"]["density_kg_m3"] is None]
    non_solid = [key for key, row in items.items() if not row["solids"]]
    total.update(mass_complete=not (missing or non_solid), missing_density=missing, non_solid=non_solid)
    if total["mass_complete"]:
        total.update(combine_mass_properties(list(items.values())))
    else:
        total.update(mass=None, mass_center=None, inertia_kg_mm2=None)
    return items, total


def inspect_parts(parts, plan):
    if plan.component_materials:
        items, total = material_metrics(parts, plan)
    else:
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
            if plan.component_materials:
                raise ValueError("mass check requires solid components with known material density")
            raise ValueError("mass check requires material density")
        error = abs(value - c.target)
        report["checks"].append(
            c.model_dump() | dict(measured=value, error=error, passed=error <= c.tolerance)
        )
    return report


def checked_common(left, right):
    """An unfinished Boolean must never be counted as an empty intersection."""
    inputs, tools = TopTools_ListOfShape(), TopTools_ListOfShape()
    inputs.Append(left.wrapped)
    tools.Append(right.wrapped)
    algorithm = BRepAlgoAPI_Common()
    algorithm.SetNonDestructive(True)
    algorithm.SetArguments(inputs)
    algorithm.SetTools(tools)
    algorithm.Build()
    if not algorithm.IsDone() or algorithm.Shape().IsNull():
        raise ValueError("intersection failed")
    common = cq.Shape.cast(algorithm.Shape())
    if not common.isValid():
        raise ValueError("invalid intersection")
    volumes = [volume_properties(s).Mass() for s in common.Solids()]
    if any(not math.isfinite(v) or v <= 0 for v in volumes):
        raise ValueError("invalid intersection volume")
    return common, math.fsum(volumes)


def interference(parts, clearance=False, threshold=1e-7):
    if not math.isfinite(threshold) or threshold < 0:
        raise ValueError("invalid interference threshold")
    boxes = {k: geometry_bounds(v) for k, v in parts.items()}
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
            if not math.isfinite(distance) or distance < 0:
                raise ValueError(f"invalid distance between {a} and {b}")
            if gap is None or distance < gap["mm"]:
                gap = dict(a=a, b=b, mm=distance)
        if lower > 1e-7:
            continue
        try:
            common, volume = checked_common(left, right)
        except (ValueError, RuntimeError) as exc:
            raise ValueError(f"cannot verify {a} vs {b}: {exc}") from exc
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
