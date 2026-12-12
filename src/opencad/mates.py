"""Local rigid-body assembly solve in mm and radians with world-space acceptance checks."""

import math
from dataclasses import dataclass

import cadquery as cq
import numpy as np
from OCP.BRepAdaptor import BRepAdaptor_Curve, BRepAdaptor_Surface
from scipy.optimize import least_squares
from scipy.spatial.transform import Rotation

from .features import only, select
from .ir import Mate

# Number of independent scalar conditions for an isolated, regular pair.
CONSTRAINTS = {
    "coincident": 3,
    "distance": 1,
    "on_plane": 1,
    "on_axis": 2,
    "concentric": 4,
    "plane": 3,
    "parallel": 2,
    "perpendicular": 1,
    "angle": 1,
}


def unit(v):
    length = np.linalg.norm(v)
    if not np.isfinite(length) or length < 1e-14:
        raise ValueError("direction must be nonzero and finite")
    return np.asarray(v) / length


@dataclass(frozen=True)
class Pose:
    r: np.ndarray
    t: np.ndarray

    def after(self, other):
        return Pose(self.r @ other.r, self.r @ other.t + self.t)

    def moved(self, shape):
        v = Rotation.from_matrix(self.r).as_rotvec()
        angle = np.linalg.norm(v)
        if angle < 1e-14:
            return shape.moved(cq.Location(tuple(self.t))) if self.t.any() else shape
        return shape.moved(cq.Location(tuple(self.t), tuple(v / angle), math.degrees(angle)))


IDENTITY = Pose(np.eye(3), np.zeros(3))


def prescribed(chain):
    pose = IDENTITY
    for j in chain:
        if j.kind == "prismatic":
            pose = Pose(np.eye(3), unit(j.axis) * j.value).after(pose)
        elif j.kind == "revolute":
            r = Rotation.from_rotvec(unit(j.axis) * math.radians(j.value)).as_matrix()
            pose = Pose(r, j.origin - r @ j.origin).after(pose)
    return pose


@dataclass(frozen=True)
class Reference:
    point: np.ndarray
    direction: np.ndarray | None
    kind: str

    def at(self, pose):
        return Reference(
            pose.r @ self.point + pose.t,
            None if self.direction is None else pose.r @ self.direction,
            self.kind,
        )

    def check(self, kind):
        if self.direction is None or self.kind not in ("datum", kind) and kind != "direction":
            raise ValueError(f"expected {kind} reference, got {self.kind}")


def resolve(anchor, parts):
    """Bind once in the rest frame. Never reselect by proximity after moving a part."""
    if anchor.entity == "datum":
        return Reference(
            np.array(anchor.point), unit(anchor.direction) if anchor.direction else None, "datum"
        )
    sub = only(select(parts[anchor.component], anchor.entity, **anchor.selector))
    center = np.array(sub.Center().toTuple())
    if anchor.entity == "vertex":
        return Reference(center, None, "point")
    geometry = sub.geomType()
    if geometry == "PLANE":
        return Reference(center, unit(sub.normalAt().toTuple()), "plane")
    if geometry == "LINE":
        return Reference(center, unit(sub.tangentAt().toTuple()), "axis")
    if geometry == "CIRCLE":
        circle = BRepAdaptor_Curve(sub.wrapped).Circle()
        return Reference(
            np.array(circle.Location().Coord()), unit(circle.Axis().Direction().Coord()), "axis"
        )
    if geometry == "CYLINDER":
        axis = BRepAdaptor_Surface(sub.wrapped).Cylinder().Axis()
        d = unit(axis.Direction().Coord())
        p = np.array(axis.Location().Coord())
        return Reference(p + d * ((center - p) @ d), d, "axis")
    raise ValueError(f"unsupported {geometry} reference, use a local datum")


def angle(u, v):
    return math.atan2(np.linalg.norm(np.cross(u, v)), np.dot(u, v))


@dataclass(frozen=True)
class Pair:
    spec: Mate
    a: Reference
    b: Reference
    sign: int

    def errors(self, poses, *, measure=False, scale=None):
        m = self.spec
        a, b = self.a.at(poses[m.a.component]), self.b.at(poses[m.b.component])
        u, v = a.direction, b.direction
        d = b.point - a.point
        linear, angular = [], []
        if m.kind == "coincident":
            linear = d
        elif m.kind == "distance":
            linear = [np.linalg.norm(d) - m.value]
        elif m.kind in ("on_plane", "plane"):
            linear = [np.dot(d, u) - m.value]
        elif m.kind in ("on_axis", "concentric"):
            linear = d - u * np.dot(d, u)
        if m.kind in ("plane", "parallel", "concentric"):
            angular = [angle(u, self.sign * v)] if measure else u - self.sign * v
        elif m.kind in ("perpendicular", "angle"):
            angular = [angle(u, v) - math.radians(90 if m.kind == "perpendicular" else m.value)]
        if measure:
            mm = float(np.linalg.norm(linear))
            deg = math.degrees(np.linalg.norm(angular))
            return dict(
                id=m.id,
                kind=m.kind,
                error_mm=mm,
                error_deg=deg,
                passed=mm <= m.tolerance_mm and deg <= m.tolerance_deg,
            )
        if scale is not None:
            return [*(e / scale for e in linear), *angular]
        return [
            *(e / m.tolerance_mm for e in linear),
            *(e / math.radians(m.tolerance_deg) for e in angular),
        ]


def bind(m, parts, fixed):
    try:
        a, b = (resolve(ref, parts) for ref in (m.a, m.b))
        if m.kind in ("on_plane", "plane"):
            a.check("plane")
        if m.kind in ("concentric", "on_axis"):
            a.check("axis")
        sign = 1
        if m.kind in ("parallel", "plane", "concentric", "perpendicular", "angle"):
            a.check("direction")
            b.check({"plane": "plane", "concentric": "axis"}.get(m.kind, "direction"))
            dot = a.at(fixed[m.a.component]).direction @ b.at(fixed[m.b.component]).direction
            if m.alignment == "opposite" or (m.alignment == "nearest" and dot < 0):
                sign = -1
        return Pair(m, a, b, sign)
    except (ValueError, KeyError, TypeError) as exc:
        raise ValueError(f"mate {m.id}: {exc}") from exc


def groups(chains, mates):
    """A tree with a joint to world belongs to the ground node (None)."""
    graph = {}
    for m in mates:
        for anchor in (m.a, m.b):
            if anchor.component not in chains:
                raise ValueError(f"mate {m.id}: unknown component {anchor.component}")
        a, b = (chains[ref.component][0] for ref in (m.a, m.b))
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)
    seen = set()
    pending = [None]
    while pending:
        name = pending.pop()
        if name not in seen:
            seen.add(name)
            pending.extend(graph.get(name, ()))
    floating = sorted(graph.keys() - seen)
    if floating:
        raise ValueError(f"floating mate group {floating} needs a joint to world")
    if len(seen) > 25:
        raise ValueError("at most 24 movable mate groups")
    return sorted(seen - {None})


def solve(parts, chains, mates, origin):
    names = groups(chains, mates)
    fixed = {k: prescribed(chain) for k, (_, chain) in chains.items()}
    pairs = [bind(m, parts, fixed) for m in mates]
    refs = sorted({ref.component for m in mates for ref in (m.a, m.b)})
    pivots = {k: np.array(parts[k].Center().toTuple()) for k in names}
    length = max([1.0] + [parts[k].BoundingBox().DiagonalLength for k in refs])

    def positions(x):
        offsets = {None: IDENTITY}
        for i, k in enumerate(names):
            move = x[6 * i : 6 * i + 6]
            r = Rotation.from_rotvec(move[3:]).as_matrix()
            offsets[k] = Pose(r, pivots[k] - r @ pivots[k] + move[:3] * length)
        return {k: offsets.get(root, IDENTITY).after(fixed[k]) for k, (root, _) in chains.items()}

    def residual(x):
        poses = positions(x)
        return np.array([value for pair in pairs for value in pair.errors(poses)])

    size = 6 * len(names)
    x = np.zeros(size)
    evaluations = 0
    if size:

        def fit(seed, method):
            return least_squares(
                residual,
                seed,
                method=method,
                jac="3-point",
                max_nfev=120,
                ftol=1e-13,
                xtol=1e-13,
                gtol=1e-13,
            )

        result = fit(x, "dogbox")
        evaluations += result.nfev
        # Break symmetry at zero-length distances or exactly reversed directions.
        candidate = positions(result.x)
        if not all(p.errors(candidate, measure=True)["passed"] for p in pairs):
            retry = fit(np.linspace(-0.06, 0.08, size), "trf")
            evaluations += retry.nfev
            if retry.cost < result.cost:
                result = retry
        x = result.x
    poses = positions(x)
    errors = [p.errors(poses, measure=True) for p in pairs]
    failed = [e for e in errors if not e["passed"]]
    if failed:
        detail = ", ".join(
            f"{e['id']} ({e['error_mm']:.6g} mm, {e['error_deg']:.6g} deg)" for e in failed
        )
        raise ValueError(f"mates outside tolerance: {detail}")
    # Use a local rotation increment, avoiding rotation-vector coordinate singularities.
    rank = 0
    if size:

        def perturb(delta):
            adjusted = {}
            for i, k in enumerate(names):
                inc = delta[i * 6 : i * 6 + 6]
                r = Rotation.from_rotvec(inc[3:]).as_matrix()
                center = poses[k].r @ pivots[k] + poses[k].t
                adjusted[k] = Pose(r, center - r @ center + inc[:3] * length)
            candidate = {k: adjusted.get(chains[k][0], IDENTITY).after(poses[k]) for k in refs}
            return np.array([v for p in pairs for v in p.errors(candidate, scale=length)])

        jac = np.column_stack([(perturb(dx) - perturb(-dx)) / 2e-6 for dx in np.eye(size) * 1e-6])
        singular = np.linalg.svd(jac, compute_uv=False)
        rank = int(np.sum(singular > max(1.0, singular[0]) * 1e-7))
    transforms = {}
    for k, pose in poses.items():
        world = Pose(pose.r, pose.t + origin)
        parts[k] = world.moved(parts[k])
        transforms[k] = {"rotation": world.r.tolist(), "translation_mm": world.t.tolist()}
    conditions = sum(CONSTRAINTS[m.kind] for m in mates)
    return dict(
        groups=names,
        rank=rank,
        dof=size - rank,
        conditions=conditions,
        redundant=conditions - rank,
        evaluations=evaluations,
        residuals=errors,
        transforms=transforms,
    )
