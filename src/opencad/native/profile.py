"""Analytic XY geometry for the native adapter, before entering the COM process."""

import math
from collections import Counter


def arc_geometry(arc):
    """Find the circumcenter and the signed traversal through the middle point."""
    a, b, c = arc["start"], arc["mid"], arc["end"]
    ux, uy = b[0] - a[0], b[1] - a[1]
    vx, vy = c[0] - a[0], c[1] - a[1]
    u2, v2 = ux * ux + uy * uy, vx * vx + vy * vy
    det = ux * vy - uy * vx
    if min(math.dist(a, b), math.dist(a, c), math.dist(b, c)) < 1e-6 or abs(det) <= 1e-10 * max(u2, v2):
        raise ValueError("Native arc needs three distinct, non-collinear points")
    x = (u2 * vy - v2 * uy) / (2 * det)
    y = (ux * v2 - vx * u2) / (2 * det)
    center = [a[0] + x, a[1] + y]
    if max(abs(center[0]), abs(center[1]), math.hypot(x, y)) > 1e6:
        raise ValueError("Native arc center or radius out of range")
    return {**arc, "center": center, "direction": 1 if det > 0 else -1}


def arc_angles(item):
    x, y = item["center"]
    a, b, direction = item["start"], item["end"], item["direction"]
    initial = math.atan2(a[1] - y, a[0] - x)
    sweep = (direction * (math.atan2(b[1] - y, b[0] - x) - initial)) % math.tau
    return initial, direction * sweep


def positive_arc_loop(profile):
    """Only infer +Z for one ordered counterclockwise contour with unambiguous winding."""
    if any(item["kind"] not in ("line", "arc") for item in profile):
        return False
    if len({tuple(item["start"]) for item in profile}) != len(profile):
        return False
    x, y = profile[0]["start"]
    terms = []
    for item, following in zip(profile, profile[1:] + profile[:1]):
        a, b = item["start"], item["end"]
        if b != following["start"]:
            return False
        # Twice the signed area of the chord polygon plus each circular segment.
        terms.append((a[0] - x) * (b[1] - y) - (a[1] - y) * (b[0] - x))
        if item["kind"] == "arc":
            _, angle = arc_angles(item)
            terms.append(math.dist(a, item["center"]) ** 2 * (angle - math.sin(angle)))
    return math.fsum(terms) > 1e-12


def radial_limits(profile, start, nx, ny):
    """Signed distances to the axis, including analytic extrema inside curved segments."""

    def distance(point):
        return nx * (point[0] - start[0]) + ny * (point[1] - start[1])

    endpoints = Counter()
    for item in profile:
        kind = item["kind"]
        if kind in ("line", "arc"):
            a, b = item["start"], item["end"]
            if math.dist(a, b) < 1e-6:
                raise ValueError("Degenerate native revolve segment")
            endpoints.update((tuple(a), tuple(b)))
            yield distance(a)
            yield distance(b)
            if kind == "arc":
                direction = item["direction"]
                initial, sweep = arc_angles(item)
                radius = math.dist(a, item["center"])
                for sign in (-1, 1):
                    angle = math.atan2(sign * ny, sign * nx)
                    if (direction * (angle - initial)) % math.tau <= abs(sweep):
                        yield distance(item["center"]) + sign * radius
        elif kind == "polygon":
            yield from map(distance, item["points"])
        elif kind == "rectangle":
            x, y = item["origin"]
            for u in (x, x + item["width"]):
                for v in (y, y + item["height"]):
                    yield distance((u, v))
        elif kind in ("circle", "ellipse"):
            offset = distance(item["center"])
            extent = item["radius"] if kind == "circle" else math.hypot(nx * item["rx"], ny * item["ry"])
            yield offset - extent
            yield offset + extent
        else:
            raise ValueError("Unsupported native revolve section")
    if any(count != 2 for count in endpoints.values()):
        raise ValueError("Native revolve requires closed, unbranched line and arc loops")


def revolve_side(profile, origin, start, end):
    """The sign of (axis direction cross section radius).z is constant on one side."""
    if start[2] != origin[2] or end[2] != origin[2]:
        raise ValueError("Native revolve axis must be coplanar with the XY sketch")
    ux, uy = end[0] - start[0], end[1] - start[1]
    length = math.hypot(ux, uy)
    if length < 1e-6:
        raise ValueError("Native revolve requires distinct axis endpoints")
    local = (start[0] - origin[0], start[1] - origin[1])
    distances = list(radial_limits(profile, local, -uy / length, ux / length))
    low, high = min(distances), max(distances)
    if low < -1e-8 and high > 1e-8:
        raise ValueError("Native revolve section must not cross the axis")
    if max(abs(low), abs(high)) <= 1e-8:
        raise ValueError("Native revolve section lies on the axis")
    return 1 if high > 1e-8 else -1
