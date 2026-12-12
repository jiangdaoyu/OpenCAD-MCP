"""Mechanical validation at the B-Rep, independent of display resolution."""

from math import (
    acos,
    atan2,
    cos,
    degrees,
    dist,
    hypot,
    pi,
    radians,
    remainder,
    sin,
    sqrt,
    tan,
    tau,
)

import pytest
from OCP.gp import gp_Dir, gp_Lin, gp_Pnt
from OCP.IntCurvesFace import IntCurvesFace_ShapeIntersector

from opencad.analysis import interference
from opencad.mechanics import build, catalog, kinematics, sheet_blanks


def _pose_matches_solids(kind, parts, pose):
    points = pose["points"]

    def centre(name):
        return parts[name].Center().toTuple()

    if kind == "robot_leg":
        assert centre("foot_pad")[:2] == pytest.approx(points["foot"][:2])
        assert centre("knee_pin")[:2] == pytest.approx(points["knee"][:2])
    if kind == "robot_arm":
        # The flange is symmetric about the midplane from tool to TCP.
        assert centre("flange") == pytest.approx(
            [(a + b) / 2 for a, b in zip(points["tool"], points["tcp"], strict=True)]
        )
        assert centre("wrist_pin") == pytest.approx(points["pitch"])
    if kind == "roller_conveyor":
        assert len(parts) == 170
        for key, target in points.items():
            assert centre(key) == pytest.approx(target, abs=1e-6)
    if kind == "planetary":
        for name, target in points.items():
            assert centre(name) == pytest.approx(target, abs=1e-5)
    if kind in ("slider_crank", "engine"):
        for name, target in points.items():
            if name.startswith("wrist"):
                assert centre(name) == pytest.approx(target, abs=1e-7)
    if kind == "centrifugal_pump":
        # A rotated hub alone would leave the off-axis vane tips stationary.
        expected = atan2(-0.5, 0.81) + radians(pose["angles"]["impeller"])
        assert any(
            abs(remainder(atan2(p.y, p.x) - expected, tau)) < 1e-6
            for p in (v.Center() for v in parts["impeller"].Vertices())
        )


@pytest.mark.parametrize("kind", sorted(catalog()))
def test_catalog_build_rebuild_and_clearance(kind):
    record = catalog()[kind]
    default = build(kind, {})
    check = record["check"]
    box = default[check["component"]].BoundingBox()
    assert getattr(box, check["axis"] + "len") == pytest.approx(check["size"], abs=check["tolerance"])
    other = build(kind, record["variant"])
    assert default.keys() == other.keys()
    initial = kinematics(kind, {})
    for model, params in [(default, {}), (other, record["variant"])]:
        assert all(v.ShapeType() == "Solid" and v.isValid() and v.Volume() > 0 for v in model.values())
        assert not interference(model)["interference"]
        if initial:
            _pose_matches_solids(kind, model, kinematics(kind, params))
    if initial:
        assert initial != kinematics(kind, record["variant"])
        for key, shape in default.items():
            assert other[key].Volume() == pytest.approx(shape.Volume(), rel=2e-6)
    else:
        assert any(
            abs(shape.Volume() - other[k].Volume()) > 1e-5
            or dist(shape.Center().toTuple(), other[k].Center().toTuple()) > 1e-5
            for k, shape in default.items()
        )


def test_spur_flanks_follow_involute():
    gear = build("spur_gear", {})["body"]
    base = 24 * cos(radians(20))
    flanks = [e for e in gear.Edges() if e.geomType() == "BSPLINE"]
    assert len(flanks) == 2 * 2 * 24
    # 24 interior samples per top and bottom flank. Compare to analytical
    # polar thickness on that circle, measuring circumferential deviation.
    for edge in flanks:
        for i in range(1, 25):
            point = edge.positionAt(i / 25)
            r = hypot(point.x, point.y)
            alpha = acos(base / r)
            expected = pi / 48 + tan(radians(20)) - radians(20) - 0.05 / 48 - tan(alpha) + alpha
            measured = abs(remainder(atan2(point.y, point.x), pi / 12))
            assert abs(measured - expected) * r < 1e-5


@pytest.mark.parametrize("helix", [-20, 20])
def test_signed_helix_lead(helix):
    gear = build("helical_gear", {"helix": helix})["body"]
    tips = [p for p in (vert.Center() for vert in gear.Vertices()) if hypot(p.x, p.y) > 25.99]
    start = [degrees(atan2(p.y, p.x)) for p in tips if abs(p.z) < 1e-5]
    end = [degrees(atan2(p.y, p.x)) for p in tips if abs(p.z - 10) < 1e-5]
    assert len(start) == len(end) == 48
    twist = degrees(10 * tan(radians(helix)) / 24)
    for theta in start:
        assert min(abs(remainder(theta + twist - a, 360)) for a in end) < 0.001


@pytest.mark.parametrize("kind", ["bolt", "nut"])
def test_true_thread_by_radial_sections_and_volume(kind):
    body = build(kind, {})["body"]
    ray = IntCurvesFace_ShapeIntersector()
    ray.Load(body.wrapped, 1e-7)
    pitch = 1.25
    radius = 4 + (0.04 * pitch if kind == "nut" else 0)
    root = radius - 5 * sqrt(3) / 16 * pitch
    area = pi * (root**2 / 4 + radius**2 / 8 + 5 * (root**2 + root * radius + radius**2) / 24)
    hex_area = sqrt(3) / 2 * 13**2
    measured = (body.Volume() - 5 * hex_area) / 20 if kind == "bolt" else hex_area - body.Volume() / 6.5
    assert measured == pytest.approx(area, rel=1e-5)
    # Angular progression by one revolution corresponds to one pitch.
    for a in (0.25, 1.1, 2.5, 3.8, 4.9):
        for f in (0, 0.06, 0.2, 0.3, 0.39, 0.5, 0.7, 0.8, 0.94):
            z = (2 + a / tau + f) * pitch
            expected = min(radius, max(root, radius - sqrt(3) * (min(f, 1 - f) - 1 / 16) * pitch))
            line = gp_Lin(gp_Pnt(0, 0, z), gp_Dir(cos(a), sin(a), 0))
            ray.Perform(line, 1e-7, 15)
            hit = min(ray.WParameter(i) for i in range(1, ray.NbPnt() + 1))
            assert hit == pytest.approx(expected, abs=1e-5)


def test_kinematic_loops():
    for angle in range(0, 361, 15):
        stage = kinematics("planetary", {"angle": angle})
        angles = stage["angles"]
        assert angles["carrier"] == pytest.approx(angle / 4)
        assert angles["planet_0"] == pytest.approx(10 - angle / 2)
        for center in stage["points"].values():
            assert hypot(*center[:2]) == pytest.approx(27)
        bank = kinematics("engine", {"angle": angle})["points"]
        for i in range(4):
            pin, wrist = bank[f"pin_{i}"], bank[f"wrist_{i}"]
            assert hypot(*pin[:2]) == pytest.approx(15)
            assert dist(pin, wrist) == pytest.approx(60)
            assert wrist[0] == 0 and 45 <= wrist[1] <= 75
            assert wrist[1] == pytest.approx(bank[f"wrist_{3 - i}"][1])
    arm = kinematics("robot_arm", {f"j{i}": 0 for i in range(1, 7)})
    assert arm["points"]["tcp"] == pytest.approx([0, 0, 397])
    leg = kinematics("robot_leg", {"hip": 0, "knee": 0})
    assert leg["points"]["foot"] == pytest.approx([0, -215, 0])


def test_sheet_neutral_axis_volume():
    # The actual tray volume equals area times thickness at K=0.5.
    blank = sheet_blanks(k=0.5)["tray"]
    tray = build("sheet_enclosure", {})["tray"]
    assert tray.Volume() == pytest.approx(blank["length"] * blank["span"] * 1.5)
    assert sum(blank["bends"]) == pytest.approx(blank["length"])


@pytest.mark.parametrize(
    ("kind", "params"),
    [
        ("gear", {}),
        ("spur_gear", {"teeth": 20.5}),
        ("planetary", {"planets": 5}),
        ("spring", {"turns": 1e6}),
        ("bolt", {"pitch": 0}),
        ("bolt", {"length": 1000}),
        ("ball_bearing", {"balls": 30}),
        ("engine", {"rod": 32}),
        ("engine", {"cylinders": 0}),
        ("robot_leg", {"knee": 141}),
        ("robot_arm", {"j1": 185}),
        ("link", {"diameter": float("nan")}),
        ("bushing", {"bore": 21}),
        ("motor_housing", {"fins": True}),
        ("cam", {"unknown": 42}),
    ],
)
def test_invalid_parameters(kind, params):
    with pytest.raises(ValueError):
        build(kind, params)


def test_conveyor_reverse_motion_and_alternate_size():
    params = {"angle": -90, "rollers": 6, "radius": 22, "width": 180, "height": 125, "pitch": 54}
    pose = kinematics("roller_conveyor", params)
    parts = build("roller_conveyor", params)
    assert len(parts) == 110
    assert not interference(parts)["interference"]
    assert parts["rail_front"].BoundingBox().xlen == pytest.approx(324)
    assert parts["pallet"].Center().toTuple() == pytest.approx((135 - 11 * pi, 0, 157))
    assert parts["grip"].Center().toTuple() == pytest.approx((0, 143, 167))
    assert pose["dof"] == 1 and set(pose["angles"].values()) == {-90}
    assert parts["belt_0"].Center().y == pytest.approx(-116.25)
    assert parts["belt_1"].Center().y == pytest.approx(-127.75)
    # Timing witness on the last output pulley must turn with the input.
    witness = [
        e.arcCenter().toTuple()
        for e in parts["outer_pulley_5"].Edges()
        if e.geomType() == "CIRCLE" and abs(e.radius() - 1.8) < 1e-7
    ]
    assert min(dist(p, (270, -133, 139.3)) for p in witness) < 1e-6


@pytest.mark.parametrize(
    "overrides",
    [
        {"angle": 1000},
        {"rollers": 21},
        {"rollers": 8.5},
        {"radius": 32, "pitch": 60},
        {"width": 120},
        {"height": 100},
    ],
)
def test_conveyor_bounds(overrides):
    with pytest.raises(ValueError):
        build("roller_conveyor", overrides)
