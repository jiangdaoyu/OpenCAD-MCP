"""Revolved stock, rolling elements, transmission parts, and helical geometry."""

from math import pi, sin, sqrt

import cadquery as cq

from ._common import around, box, capsule, count, cylinder, part, require, spin, tube


@part(("body", "x", 80, 0.02), {"width": 11}, representation="geometric")
def flange(outer=80, bore=24, width=10, pcd=58, holes=6, hole=6):
    """Flat drilled flange with a through bore and bolt circle."""
    n = count(holes, 2, 48, "holes")
    require(0 < bore < pcd - hole and pcd + hole < outer, "Bolt holes must lie in annulus")
    require(pcd * sin(pi / n) > hole, "Adjacent bolt holes touch")
    return (
        cq.Workplane("XY")
        .circle(outer / 2)
        .circle(bore / 2)
        .pushPoints(list(around(pcd / 2, n)))
        .circle(hole / 2)
        .extrude(width)
        .val()
    )


@part(("body", "z", 60, 0.02), {"length": 70}, representation="geometric")
def shaft(diameter=20, length=60, shoulder=28, collar=10):
    """Stepped shaft with a centred integral collar and two journals."""
    require(shoulder > diameter and collar < length, "Collar must fit and stand proud of shaft")
    return cylinder(diameter / 2, length).fuse(cylinder(shoulder / 2, collar, (length - collar) / 2))


@part(("body", "z", 18, 0.01), {"length": 20}, representation="geometric")
def bushing(outer=20, bore=12, length=18):
    """Straight sleeve or plain journal bearing."""
    return tube(outer / 2, bore / 2, length)


@part(("body", "x", 30, 0.01), {"length": 32}, representation="geometric")
def key(width=6, height=5, length=30):
    """Parallel shaft key with round ends."""
    require(width < length, "Key length must exceed width")
    return cq.Workplane("XY").slot2D(length, width).extrude(height).val()


@part(("body", "z", 35, 0.03), {"length": 36})
def spline(diameter=20, length=35, depth=2, width=3, teeth=10):
    """Straight-sided external shaft spline with square crests."""
    n = count(teeth, 3, 48, "teeth")
    r = diameter / 2
    require(depth < r / 2 and width < 2 * (r - depth) * sin(pi / n), "Spline teeth too large")
    tooth = box(r - depth - 0.1 * depth, -width / 2, 0, 1.1 * depth, width, length)
    return cylinder(r - depth, length).fuse(*(spin(tooth, 360 * i / n) for i in range(n))).clean()


@part(("body", "z", 45, 0.03), {"length": 50})
def coupling(outer=32, bore=14, length=45, screw=4):
    """Rigid coupling sleeve with two radial set screw pilot holes."""
    require(screw < min(length / 4, bore * 0.7), "Set screw pilot holes too large")
    tools = [
        cq.Solid.makeCylinder(screw / 2, outer, (0, 0, z), (1, 0, 0))
        for z in (length / 4, 3 * length / 4)
    ]
    return tube(outer / 2, bore / 2, length).cut(*tools)


@part(("outer_race", "x", 40, 0.01), {"width": 13})
def ball_bearing(outer=40, bore=20, width=12, balls=9):
    """Single row bearing with toroidal races and free balls. No cage or seals."""
    n = count(balls, 3, 36, "balls")
    require(0 < bore < outer, "Bearing bore must lie within outer ring")
    pitch = (outer + bore) / 4
    radius = min((outer - bore) * 0.15, width * 0.32)
    require(pitch * sin(pi / n) > radius, "Insufficient ball spacing")
    groove = cq.Solid.makeTorus(pitch, radius * 1.01, (0, 0, width / 2))
    inner_ring = tube(pitch - radius * 0.65, bore / 2, width).cut(groove)
    outer_ring = tube(outer / 2, pitch + radius * 0.65, width).cut(groove)
    result = {"inner_race": inner_ring, "outer_race": outer_ring}
    for i, (x, y) in enumerate(around(pitch, n)):
        result[f"ball_{i}"] = cq.Solid.makeSphere(radius, (x, y, width / 2), angleDegrees1=-90)
    return result


@part(("body", "z", 1.6, 0.02), {"outer": 18}, representation="geometric")
def washer(outer=16, bore=8.4, width=1.6):
    """Flat washer, without chamfer."""
    return tube(outer / 2, bore / 2, width)


def _thread(diameter, pitch, length):
    """Join a helical rib to a core. End trimming gives square, full-length ends."""
    require(0.2 <= pitch <= diameter / 3, "Pitch must be between 0.2 mm and one-third diameter")
    require(1 <= length / pitch <= 40, "Thread length must lie in [1, 40] turns")
    radius = diameter / 2
    root = radius - 5 * sqrt(3) / 16 * pitch
    # Overlap at the root avoids coincident faces in the fuse. The two
    # matching helices bounding a flank differ by a constant offset in Z.
    x = root - 0.04 * pitch
    half = pitch / 16 + (radius - x) / sqrt(3)
    profile = [(x, -half), (radius, -pitch / 16), (radius, pitch / 16), (x, half)]
    edges = []
    for r, z in profile:
        (helix,) = cq.Wire.makeHelix(pitch, length + 2 * pitch, r, (0, 0, z - pitch)).Edges()
        edges.append(helix)
    faces = [cq.Face.makeRuledSurface(edges[i - 1], e) for i, e in enumerate(edges)]
    for end in (False, True):
        points = [e.endPoint() if end else e.startPoint() for e in edges]
        faces.append(cq.Face.makeFromWires(cq.Wire.makePolygon(points, close=True)))
    rib = cq.Solid.makeSolid(cq.Shell.makeShell(faces))
    body = cylinder(root, length + 2 * pitch, -pitch).fuse(rib)
    thread = body.intersect(cylinder(radius + pitch, length))
    # Integrate the radial section over one turn. Reject a failed boolean
    # even when OCCT returns a valid unthreaded cylinder or empty compound.
    mean_square = root**2 / 4 + radius**2 / 8 + 5 * (root**2 + root * radius + radius**2) / 24
    require(
        len(thread.Solids()) == 1 and abs(thread.Volume() / (pi * length * mean_square) - 1) < 1e-3,
        "Failed to form a continuous V-thread at these dimensions",
    )
    return thread


def _hex(across, height, z):
    return (
        cq.Workplane("XY", origin=(0, 0, z)).polygon(6, across, circumscribed=True).extrude(height).val()
    )


@part(("body", "z", 25, 0.01), {"length": 21}, representation="geometric")
def bolt(diameter=8, pitch=1.25, length=20, across=13, head=5):
    """Hex bolt with a swept 60 degree V-thread. Length excludes the head."""
    require(across > diameter, "Head must fully cover thread")
    return _thread(diameter, pitch, length).fuse(_hex(across, head, -head))


@part(("body", "z", 6.5, 0.01), {"width": 7}, representation="geometric")
def nut(diameter=8, pitch=1.25, width=6.5, across=13):
    """Through-thread hex nut. Radial clearance is 4 percent of pitch."""
    require(across > diameter + pitch, "Insufficient nut wall")
    tap = _thread(diameter + 0.08 * pitch, pitch, width + 2 * pitch).translate((0, 0, -pitch))
    return _hex(across, width, 0).cut(tap)


@part(
    ("body", "z", 36 + 2 / (1 + (6 / (pi * 18)) ** 2) ** 0.5, 0.02),
    {"turns": 7},
    representation="geometric",
)
def spring(diameter=18, wire=2, pitch=6, turns=6):
    """Open helical spring. Diameter at wire centre, no closed end coils."""
    require(
        1 <= turns <= 48 and 2 * wire < diameter and 1.1 * wire < pitch,
        "Use 1–48 turns, diameter above two wires and pitch above 1.1 wires",
    )
    path = cq.Wire.makeHelix(pitch, turns * pitch, diameter / 2)
    profile = cq.Plane((diameter / 2, 0, 0), xDir=(1, 0, 0), normal=(0, pi * diameter, pitch))
    return cq.Workplane(profile).circle(wire / 2).sweep(path, isFrenet=True).val()


@part(("body", "x", 40, 0.02), {"offset": 6}, representation="geometric")
def cam(diameter=40, bore=10, offset=4, width=8):
    """Eccentric disc cam about the Z-axis."""
    require(0 < bore < diameter - 2 * offset, "Offset puts bore outside cam")
    return cylinder(diameter / 2, width, x=offset).cut(cylinder(bore / 2, width))


@part(("body", "x", 76, 0.02), {"span": 64}, representation="geometric")
def link(span=60, diameter=16, bore=8, width=6):
    """Round-ended link with two through pin holes, span between centres."""
    return capsule(span, diameter / 2, width, bore / 2)


@part(("body", "z", 120, 0.05), {"length": 125}, representation="geometric")
def pipe(outer=32, wall=2, length=120):
    """Straight pipe, square-cut ends."""
    return tube(outer / 2, outer / 2 - wall, length)


@part(("body", "x", 32, 0.01), {"section": 3.5}, representation="geometric")
def seal(bore=26, section=3):
    """Round section O-ring in free state."""
    require(bore > 0, "O-ring bore must be positive")
    return cq.Solid.makeTorus((bore + section) / 2, section / 2)
