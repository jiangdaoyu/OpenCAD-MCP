"""Hand-driven roller conveyor with staggered belt drives and a moving work pallet."""

from math import cos, radians, sin

import cadquery as cq

from ._common import box, capsule, count, cylinder, part, require, tube


def _motion(rollers, pitch, width, radius, height, angle):
    n = count(rollers, 6, 20, "rollers")
    require(
        22 <= radius <= 36 and 2 * radius + 6 <= pitch <= 140,
        "Use roller radii 22–36 and centre spacing from two radii + 6 to 140 mm",
    )
    require(
        160 <= width <= 950 and 115 <= height <= 550,
        "Use a 160–950 mm roller face and 115–550 mm centre height",
    )
    theta = radians(angle)
    travel = radius * theta
    require(abs(travel) <= ((n - 1) / 2 - 1.25) * pitch, "Pallet exceeds supported stroke")
    points = {
        "pallet": [(n - 1) * pitch / 2 + travel, 0, height + radius + 10],
        "grip": [42 * cos(theta), width / 2 + 53, height - 42 * sin(theta)],
    }
    angles = {}
    for i in range(n):
        points[f"roller_{i}"] = [pitch * i, 0, height]
        angles[f"roller_{i}"] = angle
    return {"dof": 1, "points": points, "angles": angles}


def _support(parts, n, pitch, half, height):
    # Make each rail in the XZ elevation. Local +Z points toward the viewer (-Y).
    rail = (
        cq.Workplane("XY")
        .center((n - 1) * pitch / 2, -14.5)
        .rect(n * pitch, 61)
        .center(-(n - 1) * pitch / 2, 14.5)
        .pushPoints([(i * pitch, 0) for i in range(n)])
        .circle(11.02)
        .extrude(12)
        .val()
    )
    vents = (
        cq.Workplane("XY")
        .pushPoints([(i * pitch, -29) for i in range(n)])
        .slot2D(pitch - 16, 12)
        .extrude(12)
        .val()
    )
    rail = rail.cut(vents)
    parts["rail_front"] = rail.moved(cq.Location(0, -half - 3, height, 90, 0, 0))
    parts["rail_rear"] = rail.moved(cq.Location(0, half + 15, height, 90, 0, 0))
    # Square tube legs, transverse hollow rectangular sections and bolted feet.
    beam = box(-19, -half - 25, height - 67, 38, 2 * half + 50, 22).cut(
        box(-16, -half - 26, height - 64, 32, 2 * half + 52, 16)
    )
    leg = cq.Workplane("XY", origin=(0, 0, 8)).rect(30, 30).rect(25, 25).extrude(height - 75).val()
    foot = (
        cq.Workplane("XY")
        .rect(64, 48)
        .pushPoints([(-24, 0), (24, 0)])
        .circle(3.5)
        .extrude(8)
        .edges("|Z")
        .fillet(4)
        .val()
    )
    for j, x in enumerate((0, (n - 1) * pitch / 2, (n - 1) * pitch)):
        parts[f"crossbar_{j}"] = beam.moved(cq.Location(x, 0, 0))
        for side, y in (("front", -half - 9), ("rear", half + 9)):
            pos = cq.Location(x, y, 0)
            parts[f"leg_{side}_{j}"] = leg.moved(pos)
            parts[f"foot_{side}_{j}"] = foot.moved(pos)


def _flanged_sleeve():
    return tube(11, 7.05, 12).fuse(tube(13.5, 7.05, 2.5, 12)).clean()


def _pulley():
    # An asymmetric timing witness lets the benchmark recover the angular
    # position of each pulley from its actual circular rims after rebuilding.
    rim = tube(17, 7, 10.5).fuse(tube(19.5, 7, 1.5), tube(19.5, 7, 1.5, 9)).clean()
    return rim.cut(cylinder(1.8, 10.5, x=14.3))


def _belt(pitch):
    # Equal wheels give a stadium on each of the two belt surfaces.
    return (
        cq.Workplane("XY")
        .center(pitch / 2, 0)
        .slot2D(pitch + 38, 38)
        .slot2D(pitch + 34, 34)
        .extrude(6)
        .val()
    )


def _station(radius, half):
    """Repeated components as (shape, local axial station, spins with shaft)."""
    plug = tube(radius - 3, 7, 12)
    sleeve = _flanged_sleeve()
    pulley = _pulley()
    washer = tube(11, 7.1, 2)
    nut = cq.Workplane("XY").polygon(6, 20, circumscribed=True).circle(7.1).extrude(10).val()
    return {
        "roller": (tube(radius, radius - 3, 2 * half), -half, True),
        "shaft": (cylinder(7, 2 * half + 82), -half - 25, True),
        "front_plug": (plug, half - 12, True),
        "rear_plug": (plug, -half, True),
        "front_bearing": (sleeve, half + 3, False),
        "rear_bearing": (sleeve.rotate((0, 0, 0), (1, 0, 0), 180), -half - 3, False),
        "thrust": (tube(10, 7.1, 3.25), half + 17.75, True),
        "inner_pulley": (pulley, half + 21, True),
        "outer_pulley": (pulley, half + 32.5, True),
        "spacer": (tube(11, 7.1, 1), half + 31.5, True),
        "front_washer": (washer, half + 43, True),
        "nut": (nut, half + 45, True),
        "collar": (tube(11, 7, 5), -half - 24.75, True),
        "rear_washer": (washer, -half - 19.75, True),
    }


def _pallet(width, pitch):
    points = [(x * pitch, y * width) for x in (-1, 1) for y in (-0.29, 0.29)]
    plate = (
        cq.Workplane("XY")
        .rect(2.5 * pitch, 0.72 * width)
        .pushPoints(points)
        .circle(4)
        .extrude(20)
        .edges("|Z")
        .fillet(8)
    )
    return (
        plate.faces(">Z")
        .workplane()
        .pushPoints([(0, -0.25 * width), (0, 0.25 * width)])
        .slot2D(1.25 * pitch, 16)
        .cutThruAll()
        .val()
    )


@part(("rail_front", "x", 640, 0.10), {"angle": 130}, motion=_motion)
def roller_conveyor(rollers=10, pitch=64, width=320, radius=24, height=160, angle=0):
    """Drive equal rollers from a hand crank via staggered open belts. Move the pallet without slip on a frame with three transverse supports."""
    pose = _motion(rollers, pitch, width, radius, height, angle)
    n, half = int(rollers), width / 2
    parts = {}
    _support(parts, n, pitch, half, height)
    station = _station(radius, half)
    belt = _belt(pitch)
    # Local XY is the elevation, local Z is the axial distance towards -Y.
    # One rigid transform per placement preserves shared prototype geometry.
    tilt = cq.Location(0, 0, height, 90, 0, 0)
    spin = cq.Location(0, 0, 0, 0, 0, -angle)
    for i in range(n):
        axis = tilt * cq.Location(i * pitch, 0, 0)
        for key, (shape, z, turns) in station.items():
            if i == 0 and key == "shaft":
                shape, z = cylinder(7, width + 92), -half - 35
            loc = axis * cq.Location(0, 0, z)
            parts[f"{key}_{i}"] = shape.moved(loc * spin if turns else loc)
    for i in range(n - 1):
        z = half + 23.25 + (i % 2) * 11.5
        parts[f"belt_{i}"] = belt.moved(tilt * cq.Location(i * pitch, 0, z))
    handle = tilt * spin
    parts["crank"] = capsule(42, 12, 8, 7).moved(handle * cq.Location(0, 0, -half - 33))
    parts["handle_pin"] = cylinder(7, 47, x=42).moved(handle * cq.Location(0, 0, -half - 72))
    parts["grip"] = tube(11, 7.1, 36).moved(handle * cq.Location(42, 0, -half - 71))
    x, y, z = pose["points"]["pallet"]
    parts["pallet"] = _pallet(width, pitch).moved(cq.Location(x, y, z - 10))
    return parts
