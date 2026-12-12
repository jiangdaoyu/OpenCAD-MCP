"""Every frozen design must pass on its B-Rep and reject a stale rebuild."""

import json
from pathlib import Path

import pytest

from opencad.engine import build
from opencad.ir import Plan

ROOT = Path(__file__).resolve().parents[1]
CASES = sorted((ROOT / "bench" / "cases").glob("L*.json"))


def test_displaced_exchange_fails_without_volume_change(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from bench import exchange_check
    from opencad.analysis import metrics

    spec = json.loads((ROOT / "bench/cases/L1_flange.json").read_text(encoding="utf-8"))
    shape = next(iter(build(Plan.model_validate(spec["plan"])).parts.values()))
    base = metrics(shape)
    assert exchange_check(base, base, spec)["passed"]
    displaced = metrics(shape.translate((0, 100, 0)))
    row = exchange_check(base, displaced, spec)
    assert row["volume_relative_error"] < 1e-8
    assert row["bounds_error_mm"] == pytest.approx(100)
    assert row["center_error_mm"] == pytest.approx(100)
    assert not row["passed"]


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_analytic_checks(path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    from bench_checks import evaluate

    spec = json.loads(path.read_text(encoding="utf-8"))
    plan = Plan.model_validate(spec["plan"])
    base = build(plan)
    changed = plan.model_copy(deep=True)
    changed.checks = []
    changed.parameters.update({name: float(value) for name, value in spec["change"].items()})
    variant = build(changed)
    from opencad.analysis import landmark_changes

    assert max(landmark_changes(base.parts, variant.parts)["landmark_distance_mm"].values()) > 1e-6
    assert max(landmark_changes(base.parts, base.parts)["landmark_distance_mm"].values()) < 1e-9
    result = evaluate(spec, base, variant)
    json.dumps(result, allow_nan=False)
    failed = [row for name in ("base", "variant") for row in result[name] if not row["passed"]]
    assert result["passed"] is True, failed
    assert result["base"] and result["variant"]
    stale = evaluate(spec, base, base)
    assert stale["passed"] is False
    assert any(not row["passed"] for row in stale["variant"])
    if path.stem == "L1_flange":
        variant.parts.clear()
        missing = evaluate(spec, base, variant)
        assert missing["passed"] is False
        assert "KeyError" in missing["variant"][-1]["reason"]
