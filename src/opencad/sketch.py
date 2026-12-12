"""Point-based sketch constraints. Literal coordinates are fixed geometry."""

import math

import cadquery as cq
import numpy as np
from scipy.optimize import least_squares


def solve(points, constraints, tolerance=1e-7):
    if len(points) > 80 or len(constraints) > 200 or not 0 < tolerance <= 0.1:
        raise ValueError("constraint budget or tolerance out of range")
    seed = np.asarray(list(points.values()), dtype=float).reshape(len(points), 2)
    refs = {}

    def residual(x):
        table = dict(zip(points, x.reshape(-1, 2)))
        result = []
        for i, c in enumerate(constraints):
            k = c["kind"]
            p = [table[q] if isinstance(q, str) else np.array(q, dtype=float) for q in c["points"]]
            v = c.get("value")
            if k == "fix":
                (a,) = p
                r = a - v
            elif k in (
                "coincident",
                "concentric",
                "horizontal",
                "vertical",
                "distance",
                "dx",
                "dy",
                "reference",
            ):
                a, b = p
                d = b - a
                if k == "reference":
                    refs[str(i)] = float(np.linalg.norm(d))
                    continue
                if k in ("coincident", "concentric"):
                    r = d
                elif k == "distance":
                    r = [np.linalg.norm(d) - v]
                elif k in ("horizontal", "vertical"):
                    r = [d[int(k == "horizontal")]]
                else:
                    r = [d[int(k == "dy")] - v]
            elif k in ("parallel", "perpendicular", "symmetric", "tangent"):
                if k == "tangent":
                    a, b, center = p
                    if v <= 0:
                        raise ValueError("invalid tangent radius")
                else:
                    a, b, c1, d = p
                u = b - a
                if np.linalg.norm(u) < 1e-12:
                    raise ValueError("zero length constraint line")
                u = u / np.linalg.norm(u)
                normal = np.array([-u[1], u[0]])
                if k == "tangent":
                    r = [abs((center - a) @ normal) - v]
                elif k == "symmetric":
                    r = [((c1 + d) / 2 - a) @ normal, (d - c1) @ u]
                else:
                    r = [(d - c1) @ (u if k == "perpendicular" else normal)]
            else:
                raise ValueError("unknown constraint " + k)
            result.extend(r)
        return np.array(result)

    x = seed.ravel()
    r = residual(x)
    rank = 0
    if r.size and x.size:
        fit = least_squares(residual, x, ftol=1e-13, xtol=1e-13, gtol=1e-13, max_nfev=250)
        x = fit.x
        rank = int(np.linalg.matrix_rank(fit.jac, tol=1e-7))
        r = residual(x)
    error = float(np.max(abs(r), initial=0))
    if error > tolerance:
        raise ValueError(f"conflicting constraints, residual={error:g}")
    dof = len(x) - rank
    state = "redundant" if len(r) > rank else ("under" if dof else "fully")
    return dict(zip(points, x.reshape(-1, 2).tolist())), dict(
        state=state, dof=dof, rank=rank, redundant=len(r) - rank, residual=error, reference=refs.copy()
    )


def sketch(entities, plane="XY", origin=(0, 0, 0), points=None, constraints=(), tolerance=1e-7):
    coords, status = solve(points or {}, constraints, tolerance)
    if plane not in ("XY", "XZ", "YZ", "YX", "ZX", "ZY"):
        raise ValueError("unknown plane")
    frame = cq.Plane.named(plane, origin)

    def point(key):
        x, y = coords[key] if isinstance(key, str) else key
        return frame.toWorldCoords((x, y))

    if not 1 <= len(entities) <= 256:
        raise ValueError("expected 1-256 entities")
    edges = []
    for entity in entities:
        a = dict(entity)
        kind = a.pop("kind")
        if kind == "line":
            edge = cq.Edge.makeLine(point(a.pop("start")), point(a.pop("end")))
        elif kind == "arc":
            edge = cq.Edge.makeThreePointArc(*(point(a.pop(i)) for i in ("start", "mid", "end")))
        elif kind == "spline":
            edge = cq.Edge.makeSpline(
                [point(p) for p in a.pop("points")], periodic=a.pop("periodic", False)
            )
        elif kind == "circle":
            edge = cq.Wire.makeCircle(a.pop("radius"), point(a.pop("center")), frame.zDir)
        elif kind == "ellipse":
            edge = cq.Wire.makeEllipse(
                a.pop("rx"), a.pop("ry"), point(a.pop("center")), frame.zDir, frame.xDir
            )
        elif kind == "rectangle":
            p = point(a.pop("origin"))
            u, v = frame.xDir * a.pop("width"), frame.yDir * a.pop("height")
            edge = cq.Wire.makePolygon([p, p + u, p + u + v, p + v], close=True)
        elif kind == "polygon":
            edge = cq.Wire.makePolygon([point(p) for p in a.pop("points")], close=True)
        elif kind == "regular":
            n = a.pop("sides")
            if not 3 <= n <= 512 or int(n) != n:
                raise ValueError("invalid number of sides")
            p = point(a.pop("center"))
            r = a.pop("radius")
            edge = cq.Wire.makePolygon(
                [
                    p + (frame.xDir * math.cos(t) + frame.yDir * math.sin(t)) * r
                    for t in (i * math.tau / n for i in range(int(n)))
                ],
                close=True,
            )
        else:
            raise ValueError(f"unknown entity {kind}")
        if a:
            raise ValueError(f"unknown fields {list(a)}")
        edges.append(edge)
    wires = cq.Wire.combine(edges, tol=tolerance)
    if not wires:
        raise ValueError("no wires")
    status["points"] = coords
    return cq.Compound.makeCompound(wires), status
