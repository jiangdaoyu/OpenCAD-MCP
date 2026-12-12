import math

import pytest

from opencad import features as f
from opencad.analysis import interference, probe
from opencad.engine import FeatureError, build, limit_kernel
from opencad.ir import Plan
from opencad.sketch import sketch, solve

limit_kernel()


def test_ellipse_length_uses_adaptive_quadrature():
    import cadquery as cq
    from scipy.special import ellipe
    from opencad.analysis import measure
    from opencad.ir import Check

    # Perimeter from the complete elliptic integral of the second kind.
    expected = 400 * ellipe(1 - (20 / 100) ** 2)
    check = Check(
        metric="edge_length", selector={"geometry": "ELLIPSE"}, target=expected, tolerance=1e-7
    )
    assert abs(measure(cq.Edge.makeEllipse(100, 20), check) - expected) < check.tolerance


def circle(z, r):
    return sketch([dict(kind="circle", center=[0, 0], radius=r)], origin=[0, 0, z])[0]


def test_profiles():
    c = circle(0, 3)
    top = circle(10, 2)
    rail = f.path([[0, 0, 0], [0, 0, 10]])
    guide = f.path([[3, 0, 0], [2, 0, 10]])
    # Multiple contours with analytic holes and a tapered extrusion.
    section = sketch(
        [
            dict(kind="rectangle", origin=[0, 0], width=20, height=10),
            dict(kind="circle", center=[3, 3], radius=1),
        ]
    )[0]
    assert f.extrude(section, 8).Volume() == pytest.approx((200 - math.pi) * 8)
    assert f.extrude(c, 5, taper=2).Volume() < math.pi * 45
    assert f.sweep(c, rail).Volume() == pytest.approx(math.pi * 90)
    assert f.loft(c, top).isValid()
    assert f.guided_loft(rail, guide, c, top).isValid()
    assert f.revolve(c, [6, 0, 0], [6, 1, 0]).Volume() == pytest.approx(108 * math.pi**2)
    assert f.path([[0, 0, 0], [2, 2, 2], [4, 0, 0]], spline=True).isValid()
    assert f.ruled(c, top).Area() > 0


@pytest.mark.parametrize(
    "entity",
    [
        dict(kind="ellipse", center=[0, 0], rx=3, ry=2),
        dict(kind="arc", start=[1, 0], mid=[0, 1], end=[-1, 0]),
        dict(kind="spline", points=[[0, 0], [1, 1], [2, 0]]),
        dict(kind="line", start=[0, 0], end=[1, 1]),
        dict(kind="polygon", points=[[0, 0], [3, 0], [3, 3]]),
        dict(kind="regular", center=[5, 5], sides=6, radius=2),
    ],
)
def test_entities(entity):
    assert sketch([entity])[0].isValid()


def test_constraint_rank():
    points = {"a": [0, 0], "b": [2, 1]}
    cs = [dict(kind="fix", points=["a"], value=[0, 0]), dict(kind="horizontal", points=["a", "b"])]
    assert solve(points, cs)[1]["dof"] == 1
    cs.extend(
        [dict(kind="distance", points=["a", "b"], value=10), dict(kind="reference", points=["a", "b"])]
    )
    p, status = solve(points, cs)
    assert p["b"] == pytest.approx([10, 0])
    assert status["state"] == "fully" and status["reference"]["3"] == pytest.approx(10)
    assert solve(points, cs + cs[:1])[1]["state"] == "redundant"
    with pytest.raises(ValueError, match="conflicting"):
        solve(points, cs + [dict(kind="vertical", points=["a", "b"])])
    for k, pts in [
        ("parallel", [[0, 0], [1, 0], [0, 3], [5, 3]]),
        ("perpendicular", [[0, 0], [1, 0], [0, 3], [0, 5]]),
        ("symmetric", [[0, 0], [1, 0], [2, 1], [2, -1]]),
        ("tangent", [[0, 0], [2, 0], [1, 1]]),
        ("vertical", [[0, 0], [0, 1]]),
        ("coincident", [[0, 0], [0, 0]]),
        ("concentric", [[0, 0], [0, 0]]),
    ]:
        assert solve({}, [dict(kind=k, points=pts, value=1)])[1]["residual"] == 0


def test_semantic_ops():
    s = f.box(10, 15, 20)
    top = {"normal": [0, 0, 1]}
    with pytest.raises(ValueError, match="expected one"):
        f.select(s, "edge", parallel=[0, 0, 1])
    assert f.select(s, "vertex", near=[10, 15, 20])[0].Center().toTuple() == (10, 15, 20)
    for size in [10, 35]:
        block = f.box(size, 15, 20)
        assert f.face(block, top).Area() == pytest.approx(size * 15)
        for fn in (f.fillet, f.chamfer):
            assert fn(block, 1, {"parallel": [0, 0, 1], "all": True}).Volume() < block.Volume()
    assert f.shell(s, -1, top).Volume() < s.Volume()
    assert f.draft(s, {"normal": [1, 0, 0]}, 2).Volume() != pytest.approx(s.Volume())
    assert f.mirror(s).Center().x == pytest.approx(-5)
    assert len(f.pattern(s, 3, offset=[15, 0, 0]).Solids()) == 3
    assert len(f.pattern(s, 4, angle=90).Solids()) == 4
    rib = sketch([dict(kind="rectangle", origin=[3, 3], width=3, height=5)])[0]
    assert f.rib(s, rib, 22).Volume() == pytest.approx(3030)
    assert f.project(rib, f.face(s, top)).isValid()
    assert probe(s, top)["inward_chord_mm"] == pytest.approx(20)


def test_boolean_and_surface():
    s = f.box(20, 20, 20)
    t = f.translate(s, [10, 0, 0])
    assert f.intersect(s, t).Volume() == pytest.approx(4000)
    assert f.fuse(s, t).Volume() == pytest.approx(12000)
    assert f.cut(s, t).Volume() == pytest.approx(4000)
    assert len(f.split(s, t).Solids()) == 2
    assert f.sphere(3).Volume() == pytest.approx(36 * math.pi)
    assert f.cone(3, 1, 8).isValid()
    assert f.nurbs(f.cylinder(3, 2)).isValid()
    assert f.solidify(f.sew(*s.Faces())).Volume() == pytest.approx(s.Volume())
    grid = [[[i, j, 0.1 * i * j] for j in range(4)] for i in range(4)]
    face = f.surface(grid)
    assert f.thicken(face, 0.2).Volume() > 0
    assert f.offset(face, 0.4).isValid()
    u0, u1, v0, v1 = face.uvBounds()
    assert f.trim(face, [u0, (u0 + u1) / 2, v0, v1]).Area() < face.Area()


def test_assembly_and_motion():
    plan = Plan(
        name="fixture",
        parameters={"gap": 4},
        features=[
            dict(id="base", op="box", args=dict(length=4, width=4, height=4)),
            dict(id="second", op="instance", inputs=["base"], args=dict(offset=[5, 0, 0])),
            dict(id="pair", op="assembly", inputs=["base", "second"]),
        ],
        joints=[
            dict(
                child="pair.second",
                parent="pair.base",
                kind="prismatic",
                axis=[1, 0, 0],
                value="=gap",
                limits=[-3, 4],
            ),
            dict(child="pair.base", kind="revolute", value=90),
        ],
    )
    model = build(plan)
    assert model.report["joint_dof"] == 2
    assert interference(model.parts, True)["min_clearance"]["mm"] == pytest.approx(5)
    plan.parameters["gap"] = -2.0
    assert interference(build(plan).parts)["interference"][0]["volume_mm3"] == pytest.approx(16)
    plan.parameters["gap"] = 5.0
    with pytest.raises(ValueError, match="outside limits"):
        build(plan)


def test_invalid_input():
    p = Plan(name="x", features=[dict(id="a", op="box", args=dict(length=0, width=1, height=2))])
    with pytest.raises(FeatureError):
        build(p)
    with pytest.raises(ValueError):
        f.pattern(f.box(1, 2, 3), 129, angle=1)


def test_local_acceptance():
    p = Plan(
        name="local",
        features=[dict(id="block", op="box", args=dict(length=20, width=16, height=12))],
        checks=[
            dict(metric="face_area", selector={"normal": [0, 0, 1]}, target=320, tolerance=0.1),
            dict(
                metric="edge_length",
                selector={"parallel": [0, 0, 1], "near": [0, 0, 2]},
                target=12,
                tolerance=0.001,
            ),
            dict(metric="wall_chord", selector={"normal": [0, 0, 1]}, target=12, tolerance=0.001),
        ],
    )
    assert all(c["passed"] for c in build(p).report["checks"])
    from opencad.native.compile import compile_plan
    from opencad.native.protocol import Submit

    p.exports = ["step"]
    with pytest.raises(ValueError, match="independent backend"):
        compile_plan(Submit(session="0" * 32, plan=p.model_dump()))
