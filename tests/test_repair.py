import math
from types import SimpleNamespace

import pytest

from opencad.analysis import interference
from opencad.features import box
from opencad.ir import Plan
from opencad.repair import repair
from opencad.store import Store
from opencad.workflow import dispatch


def stock():
    return Plan(
        name="turned",
        parameters=dict(r=6, h=4),
        features=[dict(id="part", op="cylinder", args=dict(radius="=r", height="=h"))],
        checks=[
            dict(metric="volume", target=100 * math.pi, tolerance=1e-7),
            dict(metric="z", target=4, tolerance=1e-6),
        ],
    )


RANGE = dict(parameter="r", lower=3, upper=7, check_index=0)


def test_numeric_repair_preserves_constraints_and_original(tmp_path):
    p = stock()
    requested = p.model_dump(mode="json")
    result = dispatch("repair", dict(plan=requested, adjustment=RANGE), root=tmp_path)
    assert requested == p.model_dump(mode="json")
    assert result["plan"]["parameters"]["r"] == pytest.approx(5, abs=1e-9)
    assert result["plan"]["checks"] == requested["checks"]
    assert result["plan"]["features"] == requested["features"]
    assert all(c["passed"] for c in result["report"]["checks"])
    assert result["report"]["assumptions"] == result["changes"] == result["plan"]["assumptions"]
    assert all(3 <= row["value"] <= 7 for row in result["trials"])
    assert not Store(tmp_path).head("turned")
    assert not repair(Plan(**result["plan"]), RANGE)["changes"]


def test_refuse_infeasible_numeric_repair():
    p = stock()
    with pytest.raises(ValueError, match="different signs"):
        repair(p, RANGE | dict(lower=5.5))
    with pytest.raises(ValueError, match="select a failing"):
        repair(p, RANGE | dict(check_index=1))
    with pytest.raises(ValueError, match="lower < upper"):
        repair(p, RANGE | dict(upper=2))
    p.checks[1].target = 99.0
    with pytest.raises(ValueError, match="acceptance failed"):
        repair(p, RANGE)
    p.parameters["r"] = "=h+2"
    with pytest.raises(ValueError, match="literal parameter"):
        repair(p, RANGE)
    p.checks[0].target = "=r*10"
    with pytest.raises(ValueError, match="constant-target"):
        repair(p, RANGE | dict(parameter="h"))


def test_multiple_faults_and_rejection_of_expressions(tmp_path):
    p = Plan(
        name="two",
        features=[
            dict(id="blank", op="box", args=dict(length=12, width=12, height=12)),
            *[
                dict(
                    id=name,
                    op="fillet",
                    inputs=["blank"],
                    args=dict(radius=10, selector=dict(parallel=axis, all=True)),
                )
                for name, axis in (("one", [0, 0, 1]), ("two", [1, 0, 0]))
            ],
            dict(id="end", op="translate", inputs=["two"], args=dict(offset=[40, 0, 0])),
        ],
        outputs=["one", "end"],
        checks=[dict(metric="x", target=52, tolerance=0.01)],
    )
    fixed = repair(p)
    assert len(fixed["changes"]) == 2 and len(fixed["trials"]) == 2
    assert fixed["report"]["checks"][0]["passed"]
    p.features[1].args["radius"] = "=2*5"
    with pytest.raises(ValueError, match="positive literal"):
        repair(p)
    assert not dispatch("diagnose", dict(plan=p.model_dump()), root=tmp_path)["repairable"]


def test_unknown_intersection_is_not_clearance(monkeypatch):
    import opencad.analysis as analysis

    s = box(3, 4, 5)
    parts = {"left": s, "right": s.translate((2, 0, 0))}
    with monkeypatch.context() as context:
        context.setattr(
            analysis, "volume_properties", lambda _: SimpleNamespace(Mass=lambda: float("nan"))
        )
        with pytest.raises(ValueError, match="invalid intersection volume"):
            interference(parts)
    with monkeypatch.context() as context:
        context.setattr(
            analysis,
            "BRepAlgoAPI_Common",
            lambda: SimpleNamespace(
                SetNonDestructive=lambda x: None,
                SetArguments=lambda x: None,
                SetTools=lambda x: None,
                Build=lambda: None,
                IsDone=lambda: False,
            ),
        )
        with pytest.raises(ValueError, match="intersection failed"):
            interference(parts)
    with monkeypatch.context() as context:
        context.setattr(s, "distance", lambda other: float("nan"))
        with pytest.raises(ValueError, match="invalid distance"):
            interference(parts, clearance=True)
