"""Planar slider cranks and an inline bank on a shared crankshaft."""

from math import atan2, degrees, sqrt

import cadquery as cq

from ._common import box, capsule, count, cylinder, part, polar, require, spin, tube


def _crank(crank, rod, angle, cylinders=1):
    n = count(cylinders, 1, 8, "cylinders")
    require(4 <= crank <= 80 and 3 * crank <= rod <= 8 * crank, "Require crank 4–80 and rod 3–8 cranks")
    angles = {"crankshaft": angle}
    points = {}
    for i in range(n):
        # Even banks pair mirrored throws, giving 0/180/180/0 for four.
        phase = 360 * i / n if n % 2 else 720 * min(i, n - 1 - i) / n
        x, y = polar(crank, angle + phase)
        lift = sqrt(rod**2 - x**2)
        z = i * 2.7 * crank
        points[f"pin_{i}"] = [x, y, z]
        points[f"wrist_{i}"] = [0, y + lift, z]
        angles[f"rod_{i}"] = degrees(atan2(lift, -x))
    return {"dof": 1, "angles": angles, "points": points}


def _along_y(shape):
    return shape.rotate((0, 0, 0), (1, 0, 0), -90)


def _piston(c):
    slug = cylinder(0.89 * c, 1.45 * c, -0.6 * c)
    # Two rectangular ring grooves on the crown side of the pin.
    for y in (0.5, 0.68):
        slug = slug.cut(tube(c, 0.83 * c, 0.08 * c, y * c))
    slot = box(-0.67 * c, -0.7 * c, -0.21 * c, 1.34 * c, 1.1 * c, 0.42 * c)
    bore = cylinder(0.166 * c, 2 * c, -c)
    return _along_y(slug).cut(slot, bore)


def _train(c, rod, angle, n):
    pose = _crank(c, rod, angle, n)
    web = cq.Workplane("XY").center(c / 2, 0).slot2D(1.68 * c, 0.68 * c).extrude(0.22 * c).val()
    piston = _piston(c)
    link = capsule(rod, 0.3 * c, 0.34 * c, 0.166 * c, -0.17 * c)
    journal = cylinder(0.2 * c, 1.55 * c, -1.95 * c)
    pieces = []
    parts = {}
    for i in range(n):
        x, y, z = pose["points"][f"pin_{i}"]
        w = pose["points"][f"wrist_{i}"]
        a = degrees(atan2(y, x))
        for side in (-0.44, 0.22):
            pieces.append(spin(web, a).translate((0, 0, z + side * c)))
        pieces.append(cylinder(0.16 * c, 0.5 * c, z - 0.25 * c, x, y))
        pieces.append(cylinder(0.2 * c, (1.55 if i == n - 1 else 1.9) * c, z + 0.4 * c))
        parts[f"rod_{i}"] = spin(link, pose["angles"][f"rod_{i}"]).translate((x, y, z))
        parts[f"piston_{i}"] = piston.translate(tuple(w))
        parts[f"wrist_{i}"] = tube(0.16 * c, 0.08 * c, 1.62 * c, -0.81 * c).translate(tuple(w))
    parts["crankshaft"] = journal.fuse(*pieces).clean()
    return parts


@part(("liner", "y", 57, 0.02), {"angle": 42}, motion=_crank)
def slider_crank(crank=15, rod=60, angle=32):
    """Double-web crank with a guided piston and wrist pin moving along +Y."""
    parts = _train(crank, rod, angle, 1)
    parts["liner"] = _along_y(tube(crank, 0.9 * crank, 3.8 * crank, rod - 1.6 * crank))
    return parts


@part(("block", "z", 162, 0.05), {"angle": 42}, motion=_crank)
def engine(cylinders=4, crank=15, rod=60, angle=32):
    """Inline engine short block with replaceable sleeves, piston rings and bearing webs."""
    n = count(cylinders, 2, 8, "cylinders")
    c = crank
    parts = _train(c, rod, angle, n)
    points = _crank(c, rod, angle, n)["points"]
    step = 2.7 * c
    end = -step / 2
    deck = rod + 2.2 * c
    bottom = rod - 1.6 * c
    blank = box(-1.35 * c, bottom, end, 2.7 * c, 3.8 * c, n * step)
    sockets = []
    liner = _along_y(tube(c, 0.9 * c, 3.8 * c, bottom))
    for i in range(n):
        z = i * step
        sockets.append(_along_y(cylinder(1.005 * c, 4 * c, bottom - 0.1 * c)).translate((0, 0, z)))
        parts[f"liner_{i}"] = liner.translate((0, 0, z))
        _, y, _ = points[f"wrist_{i}"]
        for j, offset in enumerate((0.51, 0.69)):
            ring = _along_y(tube(0.898 * c, 0.835 * c, 0.06 * c, offset * c))
            parts[f"ring_{i}_{j}"] = ring.translate((0, y, z))
    webs = []
    for i in range(n + 1):
        z = end + step * i
        start = z if i == 0 else z - 0.28 * c if i == n else z - 0.14 * c
        webs.append(box(-0.8 * c, -0.45 * c, start, 1.6 * c, bottom + 0.55 * c, 0.28 * c))
        parts[f"bearing_{i}"] = tube(0.265 * c, 0.202 * c, 0.26 * c, start + 0.01 * c)
        for sign in (-1, 1):
            zz = z + 0.22 * c if i == 0 else z - 0.22 * c if i == n else z
            bore = _along_y(cylinder(0.09 * c, c, deck - 0.8 * c))
            sockets.append(bore.translate((sign * 1.12 * c, 0, zz)))
    sockets.append(cylinder(0.27 * c, (n + 1) * step, end - step / 2))
    parts["block"] = blank.fuse(*webs).clean().cut(*sockets)
    return parts
