"""Check solved B-Reps as well as the numerical solver's own residuals."""

import json
import math
from pathlib import Path

import numpy as np
import pytest

from opencad.analysis import interference
from opencad.engine import build
from opencad.freecad import _request
from opencad.ir import Plan
from opencad.store import Store
from opencad.workflow import dispatch


def linkage():
    return Plan.model_validate_json(Path("examples/four_bar.json").read_bytes())


def datum(name, point=(0, 0, 0), direction=None):
    return dict(component=name, entity="datum", point=point, direction=direction)


def pair(kind, a=None, b=None, **kwargs):
    return dict(id="fit", kind=kind, a=a or datum("a"), b=b or datum("b"), **kwargs)


def fixture(*mates):
    return dict(
        version="1.1",
        name="fit",
        parameters={"gap": 5},
        datums={"pin": [3, 6, 8]},
        features=[dict(id=k, op="box", args=dict(length=2, width=2, height=2)) for k in ("a", "b")],
        outputs=["a", "b"],
        joints=[dict(kind="fixed", child="a")],
        mates=list(mates),
    )


def solve(*mates):
    return build(Plan(**fixture(*mates)))


@pytest.mark.parametrize("degrees", [25.0, 45.0, 75.0, 90.0, 110.0])
def test_parallelogram_geometry(degrees):
    p = linkage()
    p.parameters.update(angle=degrees, span=55.0, throw=22.0)
    p.origin = (4.0, -3.0, 1.0)
    m = build(p)
    state = m.report["mate_solution"]
    assert state["rank"] == 12 and state["dof"] == 0 and state["redundant"] == 6
    assert state["groups"] == ["coupler", "rocker"]
    assert all(r["passed"] for r in state["residuals"])
    assert m.report["joint_dof"] == 1
    assert m.report["total"]["valid"]
    assert not interference(m.parts)["interference"]
    theta = math.radians(degrees)
    end = np.array([22 * math.cos(theta), 22 * math.sin(theta), 9.5]) + p.origin
    assert m.parts["coupler"].Center().toTuple() == pytest.approx(end + [27.5, 0, 0])
    assert m.parts["rocker"].Center().toTuple() == pytest.approx(
        (55 + 11 * math.cos(theta) + 4, 11 * math.sin(theta) - 3, 6.5)
    )
    assert m.parts["crank"].Center().toTuple() == pytest.approx(
        (11 * math.cos(theta) + 4, 11 * math.sin(theta) - 3, 6.5)
    )
    for item in state["transforms"].values():
        assert np.linalg.det(item["rotation"]) == pytest.approx(1)
    json.dumps(m.report, allow_nan=False)


def test_discrete_samples_and_atomic_failure(tmp_path):
    store = Store(tmp_path)
    p = linkage()
    original = store.execute("link", p)
    frames = dispatch(
        "motion", dict(project="link", parameter="angle", values=[35.0, 60.0]), root=tmp_path
    )["frames"]
    for f in frames:
        assert f["mate_solution"]["dof"] == 0 and f["interference"] == []
        assert f["centers"]["coupler"][1] == pytest.approx(20 * math.sin(math.radians(f["value"])))
    assert dispatch("verify", dict(project="link"), root=tmp_path)["mate_solution"]["dof"] == 0
    bad = p.mates[0].model_copy(update={"id": "conflict", "value": 9.0})
    p.mates.append(bad)
    with pytest.raises(ValueError, match="conflict"):
        store.execute("link", p)
    assert store.head("link") == original["id"]


Z = [0, 0, 1]
X = (1, 0, 0)
Y = (0, 1, 0)
VTX = dict(component="b", entity="vertex", selector={"near": [0, 0, 0]})


@pytest.mark.parametrize(
    "spec,dof",
    [
        (pair("coincident", datum("a", "pin"), VTX), 3),
        (pair("distance", value="=gap"), 5),
        (pair("on_plane", datum("a", direction=Z), VTX, value="=-gap"), 5),
        (pair("on_axis", datum("a", "pin", Z), VTX), 4),
        (pair("parallel", datum("a", direction=X), datum("b", direction=Y)), 4),
        (pair("perpendicular", datum("a", direction=X), datum("b", direction=X)), 5),
        (pair("angle", datum("a", direction=X), datum("b", direction=Y), value=55), 5),
        (
            pair(
                "plane",
                dict(component="a", selector={"normal": Z}),
                dict(component="b", selector={"normal": Z}),
                value=3,
            ),
            3,
        ),
        (pair("concentric", datum("a", "pin", Z), datum("b", direction=Y)), 2),
    ],
)
def test_rank_and_remaining_slack(spec, dof):
    state = solve(spec).report["mate_solution"]
    assert state["rank"] == 6 - dof and state["dof"] == dof and state["redundant"] == 0
    assert state["residuals"][0]["passed"]


def test_reversed_alignment_and_prismatic_descendant():
    spec = fixture(
        pair("parallel", datum("a", direction=Z), datum("b", direction=Z), alignment="opposite")
    )
    spec["features"].append(dict(id="child", op="instance", inputs=["b"], args={"offset": [0, 0, 10]}))
    spec["outputs"].append("child")
    spec["joints"].append(dict(kind="prismatic", child="child", parent="b", value=4, axis=[0, 0, 2]))
    m = build(Plan(**spec))
    r = m.report["mate_solution"]["transforms"]["b"]["rotation"]
    assert np.array(r) @ Z == pytest.approx([0, 0, -1], abs=1e-8)
    delta = m.parts["child"].Center() - m.parts["b"].Center()
    assert delta.toTuple() == pytest.approx([0, 0, -14], abs=1e-7)


def test_circular_and_linear_edge_axis():
    spec = fixture(
        pair(
            "concentric",
            dict(component="a", entity="edge", selector={"geometry": "CIRCLE", "extreme": "+z"}),
            dict(component="b", entity="edge", selector={"parallel": Z, "near": [2, 2, 1]}),
        )
    )
    spec["features"][0] = dict(id="a", op="cylinder", args=dict(radius=2, height=4))
    m = build(Plan(**spec))
    assert m.report["mate_solution"]["dof"] == 2
    assert (
        min(
            math.hypot(e.Center().x, e.Center().y)
            for e in m.parts["b"].Edges()
            if e.geomType() == "LINE"
        )
        < 1e-7
    )


def test_anchored_redundant_and_duplicate_constraints():
    ref = pair("coincident")
    fixed = fixture(ref)
    fixed["joints"].append(dict(kind="fixed", child="b"))
    state = build(Plan(**fixed)).report["mate_solution"]
    assert state["rank"] == state["dof"] == state["evaluations"] == 0
    assert state["redundant"] == 3
    assert solve(ref, ref | dict(id="second")).report["mate_solution"]["redundant"] == 3
    with pytest.raises(ValueError, match="duplicate mate"):
        Plan(**fixture(ref, ref))
    with pytest.raises(ValueError, match="floating mate group"):
        build(Plan(**(fixture(ref) | dict(joints=[]))))


@pytest.mark.parametrize(
    "spec,reason",
    [
        (pair("angle", value=180), "angle must lie"),
        (pair("distance", value=0), "distance must be"),
        (pair("parallel", value=3), "does not accept"),
        (pair("distance", value=3, alignment="opposite"), "alignment applies"),
        (pair("coincident", datum("a", "missing")), "unknown datum"),
        (pair("coincident", datum("none")), "unknown component"),
        (pair("on_axis", dict(component="a", selector={"normal": Z})), "expected axis"),
        (pair("plane", datum("a", direction=(0, 0, 0))), "direction must be"),
        (pair("coincident", dict(component="a", selector={})), "expected one result"),
        (pair("coincident", b=datum("a")), "different components"),
        (pair("coincident", dict(component="a", entity="datum", selector={})), "datum uses"),
        (pair("coincident", dict(component="a", entity="face", point=[1, 2, 3])), "semantic selector"),
    ],
)
def test_bad_mates_fail_closed(spec, reason):
    with pytest.raises(ValueError, match=reason):
        solve(spec)


def test_versions_and_editable_export_guard():
    old = Plan(**(fixture() | dict(version="1.0")))
    assert "mates" not in old.model_dump()
    with pytest.raises(ValueError, match="1.1"):
        Plan(**(fixture(pair("coincident")) | dict(version="1.0")))
    with pytest.raises(ValueError, match="mates"):
        _request(Plan(**fixture(pair("coincident"))))
