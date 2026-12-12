"""Independent CAD-Bench acceptance against the design, for both B-Rep builds.

No rendering, model reports, library kinematics, catalog defaults or snapshots
are used as an oracle. Lengths are in millimetres and angles in degrees.
"""

from __future__ import annotations

from math import (
    acos,
    atan2,
    cos,
    degrees,
    dist,
    hypot,
    isfinite,
    pi,
    radians,
    remainder,
    sin,
    sqrt,
    tan,
    tau,
)
from typing import TYPE_CHECKING

import numpy as np
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector
from scipy.spatial.transform import Rotation

if TYPE_CHECKING:
    from opencad.engine import Model


def _circles(shape, radius):
    return [
        edge.arcCenter().toTuple()
        for edge in shape.Edges()
        if edge.geomType() == "CIRCLE" and abs(edge.radius() - radius) < 1e-5
    ]


def _bolt_circle(body, diameter, hole, n, z, check, tolerance):
    points = [p for p in _circles(body, hole / 2) if abs(p[2] - z) < tolerance]
    check("through-hole rims on upper face", len(points), n, 0, "count")
    if points:
        # One-to-one validation of evenly spaced centres. The tolerance discs
        # of different nominal holes are disjoint in these reference designs.
        nominal = [
            (diameter / 2 * cos(tau * i / n), diameter / 2 * sin(tau * i / n), z) for i in range(n)
        ]
        check(
            "largest bolt circle centre deviation",
            max(min(dist(p, q) for p in points) for q in nominal),
            0,
            tolerance,
        )


def _flange(parts, p, check):
    body = parts["body"]
    n = int(p["holes"])
    _bolt_circle(body, p["pcd"], p["hole"], n, p["width"], check, 0.02)
    net = pi / 4 * (p["outer"] ** 2 - p["bore"] ** 2 - n * p["hole"] ** 2)
    check("drilled volume", body.Volume(), net * p["width"], 1e-6 * net * p["width"], "mm³")


def _bearing(parts, p, check):
    n = int(p["balls"])
    pitch = (p["outer"] + p["bore"]) / 4
    radius = min(0.15 * (p["outer"] - p["bore"]), 0.32 * p["width"])
    check("rolling element count", sum(k.startswith("ball_") for k in parts), n, 0, "count")
    errors = []
    for i in range(n):
        center = parts[f"ball_{i}"].Center().toTuple()
        expected = (pitch * cos(tau * i / n), pitch * sin(tau * i / n), p["width"] / 2)
        errors.append(dist(center, expected))
    check("largest ball centre displacement", max(errors), 0, 0.005)
    # The fixture uses a toroidal groove one percent larger than a ball.
    for race in ("inner_race", "outer_race"):
        check(race + " radial gap", parts[race].distance(parts["ball_0"]), radius * 0.01, 0.002)


def _bolt(parts, p, check):
    body = parts["body"]
    radius, pitch = p["diameter"] / 2, p["pitch"]
    root = radius - 5 * sqrt(3) * pitch / 16
    # Integrate 1/2 * radius² over one turn, including crest and root flats.
    area = pi * (root**2 / 4 + radius**2 / 8 + 5 * (root**2 + root * radius + radius**2) / 24)
    volume = area * p["length"] + sqrt(3) / 2 * p["across"] ** 2 * p["head"]
    check("hex head plus threaded shank", body.Volume(), volume, volume * 1e-5, "mm³")
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(body.wrapped, 1e-7)
    errors = []
    for azimuth in (0.4, 2.0, 4.3):
        for phase in (0, 0.19, 0.5, 0.79):
            z = pitch * (2 + azimuth / tau + phase)
            ray.Perform(gp_Lin(gp_Pnt(0, 0, z), gp_Dir(cos(azimuth), sin(azimuth), 0)), 1e-7, 2 * radius)
            actual = min(ray.WParameter(i + 1) for i in range(ray.NbPnt()))
            slope = sqrt(3) * pitch * (min(phase, 1 - phase) - 1 / 16)
            errors.append(abs(actual - max(root, min(radius, radius - slope))))
    check("largest radial thread error over twelve probes", max(errors), 0, 0.002)


def _gear(parts, p, check):
    body = parts["body"]
    n, width = int(p["teeth"]), p["width"]
    pitch = n * p["module"] / 2
    tip = pitch + p["module"]
    vertices = [v.Center() for v in body.Vertices()]
    check("axial span", body.BoundingBox().zlen, width, 0.01 if "helix" in p else 0.005)
    tips = [v for v in vertices if abs(hypot(v.x, v.y) - tip) < 0.002]
    start = [degrees(atan2(v.y, v.x)) for v in tips if abs(v.z) < 0.002]
    end = [degrees(atan2(v.y, v.x)) for v in tips if abs(v.z - width) < 0.002]
    check("tip corners at entry", len(start), 2 * n, 0, "count")
    check("tip corners at exit", len(end), 2 * n, 0, "count")
    if "helix" in p:
        # Convert transverse pitch and helix angle into signed angular lead.
        twist = degrees(width * tan(radians(p["helix"])) / pitch)
        if start and end:
            drift = max(min(abs(remainder(a + twist - b, 360)) for b in end) for a in start)
            check("largest helical tip angular error", drift, 0, 0.001, "deg")
    else:
        pressure = radians(p["pressure"])
        base = pitch * cos(pressure)
        half = pi / (2 * n) - p["backlash"] / (2 * pitch)
        errors = []
        for edge in body.Edges():
            if edge.geomType() != "BSPLINE":
                continue
            for f in (0.2, 0.5, 0.8):
                q = edge.positionAt(f)
                r = hypot(q.x, q.y)
                alpha = acos(base / r)
                expected = half + tan(pressure) - pressure - tan(alpha) + alpha
                measured = abs(remainder(atan2(q.y, q.x), tau / n))
                errors.append(abs(measured - expected) * r)
        check("involute sample count", len(errors), 12 * n, 0, "count")
        if errors:
            check("largest circumferential flank error", max(errors), 0, 0.001)


def _housing(parts, p, check):
    body, wall = parts["body"], p["wall"]
    check("flange OD", body.BoundingBox().xlen, p["bore"] + 7 * wall, 0.03)
    _bolt_circle(body, p["bore"] + 5.2 * wall, wall, 8, p["length"], check, 0.03)
    check("uninterrupted bore rims", len(_circles(body, p["bore"] / 2)), 2, 0, "count")


def _planetary(parts, p, check):
    sun, planet, count = p["sun"], p["planet"], int(p["planets"])
    ring = sun + 2 * planet
    orbit = (sun + planet) * p["module"] / 2
    # Willis relation with the internal ring stationary.
    theta = radians(p["angle"] / (1 + ring / sun))
    for i in range(count):
        angle = theta + i * tau / count
        center = parts[f"planet_{i}"].Center().toTuple()
        pin = parts[f"pin_{i}"].Center().toTuple()
        expected = (orbit * cos(angle), orbit * sin(angle), p["width"] / 2)
        check(f"planet {i} orbit position error", dist(center, expected), 0, 0.005)
        check(f"planet {i} pin eccentricity", dist(center[:2], pin[:2]), 0, 0.005)


def _sheet(parts, p, check):
    t, r = p["thickness"], p["radius"]
    outer = r + t
    # Geometric area of two quarter-annuli. No assumption about the K factor
    # used for actual forming operations is needed to conserve solid volume.
    curved = pi / 2 * (outer**2 - r**2)
    straight_sides = 2 * (p["height"] - 2 * outer - 0.2)
    for name, web, span in (("tray", p["width"], p["depth"]), ("cover", p["depth"], p["width"])):
        span -= 2 * outer + 0.4
        volume = ((straight_sides + web - 2 * outer) * t + curved) * span
        if name == "cover":
            # Six capsule-shaped vents through the single-thickness roof.
            length, d = 0.34 * p["depth"], min(0.08 * p["depth"], 0.03 * span)
            volume -= 6 * t * (d * (length - d) + pi * d * d / 4)
        check(name + " material volume", parts[name].Volume(), volume, 1e-6 * volume, "mm³")


def _slider(parts, p, check):
    crank, rod = p["crank"], p["rod"]
    n = int(p.get("cylinders", 1))
    # The frozen four-cylinder short block pairs the two outboard throws.
    phases = {1: (0,), 4: (0, 180, 180, 0)}[n]
    for i, phase in enumerate(phases):
        a = radians(p["angle"] + phase)
        x, y = crank * cos(a), crank * sin(a)
        z = i * 2.7 * crank
        wrist = parts[f"wrist_{i}"].Center().toTuple()
        expected = (0, y + sqrt(rod * rod - x * x), z)
        check(f"wrist {i} slider position error", dist(wrist, expected), 0, 0.01)
        # Equal eyes on the connecting rod put its centroid at the midpoint.
        middle = parts[f"rod_{i}"].Center().toTuple()
        pin = tuple(2 * m - w for m, w in zip(middle, wrist))
        check(f"throw {i} reconstructed crankpin error", dist(pin, (x, y, z)), 0, 0.01)
        check(f"rod {i} eye distance", dist(pin, wrist), rod, 0.01)


def _impeller(parts, p, check):
    r, n = p["radius"], int(p["blades"])
    vertices = [v.Center().toTuple() for v in parts["impeller"].Vertices()]
    # Outer leading point in each vane's local frame. Testing the asymmetric
    # features makes a stale pose observable even when aggregate mass is fixed.
    tips = []
    for i in range(n):
        angle = radians(p["angle"]) + tau * i / n
        tips.append(
            (
                r * (0.81 * cos(angle) + 0.5 * sin(angle)),
                r * (0.81 * sin(angle) - 0.5 * cos(angle)),
                0.29 * r,
            )
        )
    check("largest vane endpoint error", max(min(dist(t, v) for v in vertices) for t in tips), 0, 0.01)
    check("cover inlet axial extent", parts["cover"].BoundingBox().zlen, 0.53 * r, 0.05)


def _leg(parts, p, check):
    hip = radians(p["hip"])
    link = hip - radians(p["knee"])
    knee = parts["knee_pin"].Center().toTuple()[:2]
    foot = parts["foot_pad"].Center().toTuple()[:2]
    x, y = p["thigh"] * sin(hip), -p["thigh"] * cos(hip)
    end = (x + p["shin"] * sin(link), y - p["shin"] * cos(link))
    check("knee centre error", dist(knee, (x, y)), 0, 0.02)
    check("foot centre error", dist(foot, end), 0, 0.02)
    check("lower link span", dist(knee, foot), p["shin"], 0.02)


def _arm(parts, p, check):
    # Independent serial-chain FK using intrinsic rotations. Verify the last
    # roll with a physical hole, since the flange centroid lies on its axis.
    angles = [p[f"j{i}"] for i in range(1, 7)]
    rotation = Rotation.identity()
    point = np.array([0.0, 0.0, 0.0])
    links = zip("zyyzyz", angles, [68, p["upper"], p["forearm"], 35, 26, 8], strict=True)
    for joint, (axis, angle, length) in enumerate(links, start=1):
        rotation *= Rotation.from_euler(axis, angle, degrees=True)
        point += rotation.apply([0, 0, length])
        if joint == 4:
            check(
                "wrist pin position error", dist(parts["wrist_pin"].Center().toTuple(), point), 0, 0.02
            )
    center = point - rotation.apply([0, 0, 4])
    check("flange centre error", dist(parts["flange"].Center().toTuple(), center), 0, 0.02)
    rim = point + rotation.apply([11.5, 0, 0])
    holes = _circles(parts["flange"], 1.5)
    check("tool bolt hole rim count", len(holes), 12, 0, "count")
    if holes:
        check("tool roll datum rim error", min(dist(rim, h) for h in holes), 0, 0.02)


def _conveyor(parts, p, check):
    """Read the shaft line, drive witness holes and transported pallet from the solids."""
    n = int(p["rollers"])
    pitch, radius, width, height = p["pitch"], p["radius"], p["width"], p["height"]
    theta = radians(p["angle"])
    check("components in the complete conveyor", len(parts), 15 * n + 20, 0, "count")
    check("roller rail length", parts["rail_front"].BoundingBox().xlen, n * pitch, 0.10)
    axes, gaps, phases, shells = [], [], [], []
    for i in range(n):
        x = i * pitch
        roller, shaft = parts[f"roller_{i}"], parts[f"shaft_{i}"]
        axes.append(dist(roller.Center().toTuple(), (x, 0, height)))
        axes.append(dist(shaft.Center().toTuple(), (x, -11 if i == 0 else -16, height)))
        shells.append(abs(roller.Volume() - pi * (radius**2 - (radius - 3) ** 2) * width))
        for side in ("front", "rear"):
            bearing = parts[f"{side}_bearing_{i}"]
            gaps.append(abs(bearing.distance(shaft) - 0.05))
        # Angular position is observable even though the outside is circular.
        for lane, axial in (("inner", 31.5), ("outer", 43)):
            target = (x + 14.3 * cos(theta), -width / 2 - axial, height - 14.3 * sin(theta))
            rims = _circles(parts[f"{lane}_pulley_{i}"], 1.8)
            phases.append(min(dist(c, target) for c in rims))
    check("largest roller or shaft centre error", max(axes), 0, 0.01)
    check("largest hollow roller volume error", max(shells), 0, 0.01, "mm³")
    check("largest sleeve radial clearance error", max(gaps), 0, 0.005)
    check("worst timing witness displacement, both lanes", max(phases), 0, 0.01)

    lengths, centers, contacts = [], [], []
    for i in range(n - 1):
        belt = parts[f"belt_{i}"]
        # Two straight spans plus a full turn at the belt neutral radius.
        length = belt.Volume() / (2 * 6)
        lengths.append(abs(length - (2 * pitch + tau * 18)))
        plane = -width / 2 - (37.75 if i % 2 else 26.25)
        centers.append(dist(belt.Center().toTuple(), ((i + 0.5) * pitch, plane, height)))
        lane = "outer" if i % 2 else "inner"
        contacts.extend(belt.distance(parts[f"{lane}_pulley_{j}"]) for j in (i, i + 1))
    check("largest belt neutral length error", max(lengths), 0, 0.02)
    check("largest alternating belt plane error", max(centers), 0, 0.01)
    check("maximum belt to pulley gap", max(contacts), 0, 0.002)

    grip = (42 * cos(theta), width / 2 + 53, height - 42 * sin(theta))
    check("crank grip position error", dist(parts["grip"].Center().toTuple(), grip), 0, 0.02)
    pallet = ((n - 1) * pitch / 2 + radius * theta, 0, height + radius + 10)
    check(
        "rolling transport displacement error", dist(parts["pallet"].Center().toTuple(), pallet), 0, 0.02
    )
    check("pallet contact height", parts["pallet"].BoundingBox().zmin, height + radius, 0.01)


def _four_bar(parts, p, check):
    t = radians(p["angle"])
    x, y = p["throw"] * cos(t), p["throw"] * sin(t)
    length = p["span"]
    ends = {
        "base": ((0, 0, 3), (length, 0, 3)),
        "crank": ((0, 0, 7), (x, y, 7)),
        "rocker": ((length, 0, 7), (length + x, y, 7)),
        "coupler": ((x, y, 11), (length + x, y, 11)),
    }
    for key, expected in ends.items():
        rims = [c for c in _circles(parts[key], 2) if abs(c[2] - expected[0][2]) < 0.001]
        check(key + " upper 4 mm bores", len(rims), 2, 0, "count")
        if rims:
            check(
                key + " largest pivot error",
                max(min(dist(p, q) for p in rims) for q in expected),
                0,
                0.001,
            )
        check(key + " thickness", parts[key].BoundingBox().zlen, 3, 0.001)


_CHECKS = {
    "four_bar": _four_bar,
    "flange": _flange,
    "ball_bearing": _bearing,
    "bolt": _bolt,
    "helical_gear": _gear,
    "motor_housing": _housing,
    "spur_gear": _gear,
    "planetary": _planetary,
    "sheet_enclosure": _sheet,
    "slider_crank": _slider,
    "centrifugal_pump": _impeller,
    "robot_arm": _arm,
    "robot_leg": _leg,
    "engine": _slider,
    "roller_conveyor": _conveyor,
}


def evaluate(spec: dict, base: Model, variant: Model) -> dict:
    """Return scalar evidence for both builds against frozen design parameters."""
    if spec["plan"].get("mates"):
        kind, prefix = "four_bar", ""
    else:
        (feature,) = spec["plan"]["features"]
        kind = feature["args"]["kind"]
        prefix = feature["id"] + "."
    evidence = {"kind": kind, "passed": True}

    def validate(model, params):
        records = []

        def check(name, measured, target, tolerance, unit="mm"):
            measured, target, tolerance = map(float, (measured, target, tolerance))
            if not all(map(isfinite, (measured, target, tolerance))):
                raise ValueError(f"Nonfinite measurement for {name}")
            error = abs(measured - target)
            records.append(
                dict(
                    name=name,
                    measured=measured,
                    target=target,
                    tolerance=tolerance,
                    unit=unit,
                    error=error,
                    passed=error <= tolerance,
                )
            )

        try:
            parts = {k.removeprefix(prefix): v for k, v in model.parts.items() if k.startswith(prefix)}
            _CHECKS[kind](parts, params, check)
        except (KeyError, ArithmeticError, ValueError, RuntimeError) as exc:
            records.append(
                dict(name="geometry inspection", passed=False, reason=f"{type(exc).__name__}: {exc}")
            )
        return records

    for name, model, change in (("base", base, {}), ("variant", variant, spec["change"])):
        records = validate(model, spec["plan"]["parameters"] | change)
        evidence[name] = records
        if not records or not all(row["passed"] for row in records):
            evidence["passed"] = False
    return evidence
