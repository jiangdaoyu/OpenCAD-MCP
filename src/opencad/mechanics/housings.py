"""Enclosure bends, finned shells and an open-impeller centrifugal pump."""

from math import pi, sqrt

import cadquery as cq

from ._common import around, box, count, cylinder, part, require, spin, tube


@part(("body", "z", 88, 0.03), {"length": 90}, representation="geometric")
def motor_housing(bore=64, length=88, wall=5, fins=16):
    """Air-cooled motor sleeve with radial fins and eight through mounting holes."""
    count_fins = count(fins, 6, 48, "fins")
    require(
        3 * wall < length and 4 * wall < bore and wall * count_fins < pi * bore,
        "Insufficient length, bore or fin spacing",
    )
    root = bore / 2 + wall
    barrel = tube(root, bore / 2, length)
    fin = box(root - 0.2 * wall, -0.25 * wall, wall, 1.7 * wall, 0.5 * wall, length - 2 * wall)
    flange = tube(root + 2.5 * wall, bore / 2 + 0.6 * wall, wall)
    fins = [spin(fin, 360 * i / count_fins) for i in range(count_fins)]
    body = barrel.fuse(flange, flange.translate((0, 0, length - wall)), *fins).clean()
    holes = [cylinder(0.5 * wall, length, x=x, y=y) for x, y in around(root + 1.6 * wall, 8)]
    return body.cut(*holes)


@part(("base", "z", 48, 0.05), {"height": 52})
def gearbox_housing(width=110, depth=80, height=48, wall=6):
    """Rounded two-shaft reducer box, removable lid, ports and four pilot holes."""
    require(min(width, depth) > 10 * wall and height > 3 * wall, "Gearbox is too small for wall")

    def rounded_block(w, d, h, r, z=0):
        return cq.Workplane("XY", origin=(0, 0, z)).rect(w, d).extrude(h).edges("|Z").fillet(r).val()

    base = rounded_block(width, depth, height, wall * 1.8).cut(
        rounded_block(width - 2 * wall, depth - 2 * wall, height, 0.8 * wall, wall)
    )
    lid = rounded_block(width, depth, wall, wall * 1.8, height)
    ports = [cylinder(wall * 1.5, height + wall, x=s * width / 5) for s in [-1, 1]]
    pilots = [
        cylinder(
            wall * 0.28, height + wall, x=a * (width / 2 - wall * 0.85), y=b * (depth / 2 - wall * 0.85)
        )
        for a in [-1, 1]
        for b in [-1, 1]
    ]
    return {"base": base.cut(*ports, *pilots), "lid": lid.cut(*ports, *pilots)}


def _channel(w, d, h, t, r):
    """U-channel, tangent quarter-circle bends with constant radial thickness."""
    R = r + t
    x = w / 2 - R
    a, b = R / sqrt(2), r / sqrt(2)
    return (
        cq.Workplane("XZ", origin=(0, d / 2, 0))
        .moveTo(-w / 2, h)
        .lineTo(-w / 2, R)
        .threePointArc((-x - a, R - a), (-x, 0))
        .lineTo(x, 0)
        .threePointArc((x + a, R - a), (w / 2, R))
        .lineTo(w / 2, h)
        .lineTo(w / 2 - t, h)
        .lineTo(w / 2 - t, R)
        .threePointArc((x + b, R - b), (x, t))
        .lineTo(-x, t)
        .threePointArc((-x - b, R - b), (-w / 2 + t, R))
        .lineTo(-w / 2 + t, h)
        .close()
        .extrude(d)
        .val()
    )


def sheet_blanks(width=120, depth=80, height=45, thickness=1.5, radius=2, k=0.42):
    """Flat stock and bend centre lines along local Y, relative to left edge."""
    t, r = thickness, radius
    require(
        0 < k < 1 and 4 * (r + t) + 1 < min(width, depth) and height > 3 * (r + t) + 1,
        "Fold clearance or neutral axis invalid",
    )
    straight = height - 2 * t - 2 * r - 0.2
    allowance = pi / 2 * (r + k * t)

    def blank(w, span):
        web = w - 2 * (r + t)
        length = 2 * straight + web + 2 * allowance
        off = straight + allowance / 2
        return {"length": length, "span": span, "bends": [off, length - off]}

    return {
        "tray": blank(width, depth - 2 * (r + t) - 0.4),
        "cover": blank(depth, width - 2 * (r + t) - 0.4),
    }


@part(("tray", "x", 120, 0.05), {"width": 125}, representation="geometric")
def sheet_enclosure(width=120, depth=80, height=45, thickness=1.5, radius=2):
    """Two crossed U-channels with four open corner reliefs and six cover vents."""
    t, r = thickness, radius
    blanks = sheet_blanks(width, depth, height, t, r)
    h = height - t - r - 0.2
    tray = _channel(width, blanks["tray"]["span"], h, t, r)
    cover = _channel(depth, blanks["cover"]["span"], h, t, r)
    cover = spin(cover.rotate((0, 0, 0), (1, 0, 0), 180), 90).translate((0, 0, height))
    sx = blanks["cover"]["span"]
    vents = (
        cq.Workplane("XY", origin=(0, 0, height - 2 * t))
        .pushPoints([(sx * (i - 2.5) / 9, 0) for i in range(6)])
        .slot2D(depth * 0.34, min(depth * 0.08, sx * 0.03), angle=90)
        .extrude(3 * t)
        .val()
    )
    return {"tray": tray, "cover": cover.cut(vents)}


def _pump_motion(radius, blades, angle):
    return {"dof": 1, "points": {"shaft": [0, 0, 0]}, "angles": {"impeller": angle, "shaft": angle}}


@part(("cover", "x", 2 * 1.43 * 45, 0.05), {"angle": 20}, motion=_pump_motion)
def centrifugal_pump(radius=45, blades=7, angle=0):
    """Open impeller, curved vanes, annular collector and tangential discharge."""
    r = radius
    n = count(blades, 4, 12, "blades")
    require(10 <= r <= 400, "Use a radius of 10 to 400 mm")
    impeller = tube(r, 0.12 * r, 0.08 * r)
    hub = tube(0.21 * r, 0.12 * r, 0.25 * r)
    blade = (
        cq.Workplane("XY", origin=(0, 0, 0.07 * r))
        .moveTo(0.25 * r, 0)
        .threePointArc((0.60 * r, -0.09 * r), (0.81 * r, -0.5 * r))
        .lineTo(0.77 * r, -0.5 * r)
        .threePointArc((0.57 * r, -0.12 * r), (0.25 * r, -0.045 * r))
        .close()
        .extrude(0.22 * r)
        .val()
    )
    impeller = impeller.fuse(hub, *(spin(blade, 360 * i / n) for i in range(n))).clean()
    cavity = cylinder(1.15 * r, 0.5 * r, -0.04 * r)
    case = tube(1.43 * r, 0.14 * r, 0.51 * r, -0.16 * r)
    cover = (
        tube(1.43 * r, 0.44 * r, 0.1 * r, 0.35 * r)
        .fuse(tube(0.55 * r, 0.44 * r, 0.48 * r, 0.4 * r))
        .clean()
    )
    point = (0, 1.11 * r, 0.16 * r)
    outlet = cq.Solid.makeCylinder(0.18 * r, 1.86 * r, point, (1, 0, 0))
    channel = cq.Solid.makeCylinder(0.12 * r, 1.9 * r, point, (1, 0, 0))
    case = case.fuse(outlet).cut(cavity, channel)
    holes = [cylinder(0.05 * r, r, -0.2 * r, x, y) for x, y in around(1.31 * r, 8)]
    return {
        "impeller": spin(impeller, angle),
        "case": case.cut(*holes),
        "cover": cover.cut(*holes),
        "shaft": cylinder(0.118 * r, r, -0.75 * r),
    }
