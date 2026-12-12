"""Involute flanks in the transverse section, root/tip arcs and planetary phasing."""

from math import atan, cos, degrees, pi, radians, sin, sqrt, tan, tau

import cadquery as cq

from ._common import count, cylinder, part, polar, require, spin, xy


def _circle(r):
    return cq.Wire.makeCircle(r, (0, 0, 0), (0, 0, 1))


def _outline(module, teeth, pressure, backlash, *, internal=False):
    """The internal cutter outlines a void, with expanded teeth and reversed clearance."""
    pitch = module * teeth / 2
    alpha = radians(pressure)
    base = pitch * cos(alpha)
    root = pitch - (1 if internal else 1.25) * module
    tip = pitch + (1.25 if internal else 1) * module
    offset = pi / (2 * teeth) + tan(alpha) - alpha
    offset += (1 if internal else -1) * backlash / (2 * pitch)
    # Roll parameter t = tangent length/base radius. Interpolate at equal t
    # to resolve the high curvature around the base circle.
    start = sqrt(max(0, (root / base) ** 2 - 1))
    stop = sqrt((tip / base) ** 2 - 1)
    ts = [start + (stop - start) * i / 24 for i in range(25)]

    def angle(t):
        return offset - t + atan(t)

    require(
        0 < angle(stop) < angle(start) < pi / teeth,
        "Tooth tip or root land vanishes. Change backlash, teeth or pressure",
    )
    require(not internal or root >= base, "Internal gear tip crosses its base circle")
    flanks = [(base * sqrt(1 + t * t), angle(t)) for t in ts]

    def point(r, a):
        return cq.Vector(*xy(r, a), 0)

    def arc(r, a, b):
        return cq.Edge.makeThreePointArc(point(r, a), point(r, (a + b) / 2), point(r, b))

    edges = []
    for n in range(teeth):
        u = n * tau / teeth
        for side in [-1, 1]:
            pts = [point(r, u + side * a) for r, a in flanks]
            if base - root > 1e-7:
                edges.append(cq.Edge.makeLine(point(root, u + side * angle(start)), pts[0]))
            edges.append(cq.Edge.makeSpline(pts, parameters=ts, tol=1e-9))
        edges.extend(
            [
                arc(tip, u - angle(stop), u + angle(stop)),
                arc(root, u + angle(start), u + tau / teeth - angle(start)),
            ]
        )
    return cq.Wire.assembleEdges(edges)


def _gear(module, teeth, width, bore, pressure, backlash, helix=0):
    teeth = count(teeth, 12, 120, "teeth")
    require(0.1 <= module <= 50 and 14 <= pressure <= 30, "Module or pressure outside range")
    require(0 <= bore < module * (teeth - 2.5), "Bore reaches tooth root")
    require(0 <= backlash < module * 0.25, "Backlash must be less than 0.25 module")
    outside = _outline(module, teeth, pressure, backlash)
    inside = [_circle(bore / 2)] if bore else []
    if helix:
        twist = degrees(width * tan(radians(helix)) / (module * teeth / 2))
        require(0.01 <= abs(twist) <= 120, "Axial twist must be between 0.01 and 120 degrees")
        return cq.Solid.extrudeLinearWithRotation(outside, inside, (0, 0, 0), (0, 0, width), twist)
    return cq.Solid.extrudeLinear(outside, inside, (0, 0, width))


@part(("body", "z", 10, 0.005), {"width": 11}, representation="geometric")
def spur_gear(module=2, teeth=24, width=10, bore=12, pressure=20, backlash=0.05):
    """Involute spur gear. Transverse module, backlash per tooth, radial roots."""
    return _gear(module, teeth, width, bore, pressure, backlash)


@part(("body", "z", 10, 0.01), {"width": 11}, representation="geometric")
def helical_gear(module=2, teeth=24, width=10, bore=12, pressure=20, backlash=0.05, helix=20):
    """Helical tooth sweep. Transverse pressure and module, signed helix angle."""
    require(1 <= abs(helix) <= 45, "Helix magnitude must lie in [1, 45] degrees")
    return _gear(module, teeth, width, bore, pressure, backlash, helix)


def _stage(module, sun, planet, planets, width, angle):
    s = count(sun, 18, 42, "sun")
    p = count(planet, 18, 36, "planet")
    n = count(planets, 2, 6, "planets")
    r = s + 2 * p
    orbit = module * (s + p) / 2
    require(0.3 <= module <= 20, "Module must lie in [0.3, 20]")
    require((r + s) % n == 0, "Equal spacing requires (ring + sun) divisible by planet count")
    require(2 * orbit * sin(pi / n) > (p + 2) * module, "Adjacent planets touch")
    carrier = angle * s / (r + s)
    angles = {"sun": angle, "carrier": carrier, "ring": 0}
    points = {}
    for i in range(n):
        a = carrier + i * 360 / n
        name = f"planet_{i}"
        points[name] = [*polar(orbit, a), width / 2]
        # At the sun contact, the relative tooth phases sum to half a pitch.
        angles[name] = ((s + p) * a - s * angle + ((p - 1) % 2) * 180) / p
    return {"dof": 1, "points": points, "angles": angles}


@part(("ring", "z", 10, 0.01), {"angle": 42}, motion=_stage, representation="geometric")
def planetary(module=1.5, sun=18, planet=18, planets=3, width=10, angle=0):
    """Single reduction, fixed internal ring, sun input, pinned carrier output."""
    state = _stage(module, sun, planet, planets, width, angle)
    m, r = module, int(sun + 2 * planet)
    sun_gear = _gear(m, sun, width, 6 * m, 20, 0.035 * m)
    wheel = _gear(m, planet, width, 4 * m, 20, 0.035 * m)
    cavity = _outline(m, r, 20, 0.035 * m, internal=True)
    rim = cq.Solid.extrudeLinear(_circle((r / 2 + 4) * m), [cavity], (0, 0, width))
    result = {
        "sun": spin(sun_gear, angle),
        "ring": spin(rim, ((planet - 1) % 2) * 180 / r),
    }
    orbit = m * (sun + planet) / 2
    # Carrier blank and eye bores are coplanar, extruded as one face.
    eyes = [_circle(4 * m)]
    for i, (key, (x, y, _)) in enumerate(state["points"].items()):
        result[key] = spin(wheel, state["angles"][key]).translate((x, y, 0))
        result[f"pin_{i}"] = cylinder(1.95 * m, width + 2.6 * m, -2.4 * m, x, y)
        eyes.append(_circle(1.96 * m).translate((x, y, 0)))
        x, y = polar(orbit * 0.69, state["angles"]["carrier"] + 360 * (i + 0.5) / planets)
        eyes.append(_circle(0.18 * orbit).translate((x, y, 0)))
    plate = cq.Solid.extrudeLinear(_circle(orbit + 3.5 * m), eyes, (0, 0, 2 * m))
    result["carrier"] = plate.translate((0, 0, -2.3 * m))
    return result
