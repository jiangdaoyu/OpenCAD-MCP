"""Bounded, non-persistent edits. No repair can replace design checks or equations."""

from pydantic import Field

from .ir import Id, Plan, Strict, bounded


class Adjustment(Strict):
    """Find a literal parameter in [lower, upper] for one constant-target check."""

    parameter: Id
    lower: float
    upper: float
    check_index: int = Field(ge=0, le=255)


def _proposal(candidate, notes, trace):
    from .engine import build

    candidate.assumptions.extend(notes)
    # Revalidate limits after adding notes and rebuild with every check enabled.
    verified = Plan.model_validate(candidate.model_dump(mode="json"))
    model = build(verified)
    return dict(changes=notes, plan=verified.model_dump(mode="json"), report=model.report, trials=trace)


def _dimension(plan, adjustment):
    from scipy.optimize import brentq
    from .engine import build

    field = adjustment.parameter
    index = adjustment.check_index
    lower, upper = bounded(adjustment.lower), bounded(adjustment.upper)
    if lower >= upper:
        raise ValueError("repair requires lower < upper")
    original = plan.parameters.get(field)
    if not isinstance(original, float):
        raise ValueError("adjustment requires an existing literal parameter")
    if index >= len(plan.checks) or not isinstance(plan.checks[index].target, float):
        raise ValueError("adjustment requires an existing constant-target check")
    baseline = build(plan, accept=False)
    if baseline.report["checks"][index]["passed"]:
        if all(row["passed"] for row in baseline.report["checks"]):
            return dict(changes=[], plan=plan.model_dump(mode="json"), report=baseline.report, trials=[])
        raise ValueError("select a failing check for adjustment")
    candidate = plan.model_copy(deep=True)
    trace = []

    def residual(value):
        candidate.parameters[field] = float(value)
        m = build(candidate, accept=False)
        row = m.report["checks"][index]
        trace.append(dict(value=value, measured=row["measured"], error=row["error"]))
        return row["measured"] - row["target"]

    # Endpoint or trial geometry failures are diagnostic evidence, not valid residuals.
    result = brentq(residual, lower, upper, maxiter=24, xtol=1e-10)
    candidate.parameters[field] = float(result)
    note = f"Proposed {field} change from {original} to {result:.12g} using check {index}. Review dependent dimensions."
    return _proposal(candidate, [note], trace)


def repair(plan, adjustment=None):
    """Return a proposal after satisfying the original acceptance checks."""
    from .engine import FeatureError, build

    if adjustment is not None:
        return _dimension(plan, Adjustment.model_validate(adjustment))
    candidate = plan.model_copy(deep=True)
    changes = {}
    trace = []
    for trial in range(9):
        try:
            model = build(candidate)
        except FeatureError as problem:
            if problem.operation not in ("fillet", "chamfer"):
                raise
            if trial == 8:
                raise ValueError("no valid repair within eight attempts") from problem
            key = "radius" if problem.operation == "fillet" else "length"
            feature = next(f for f in candidate.features if f.id == problem.feature)
            value = feature.args.get(key)
            if type(value) not in (float, int) or value <= 0:
                raise ValueError("repair requires a positive literal") from problem
            changes.setdefault((feature.id, key), value)
            feature.args[key] = value / 2
            trace.append(dict(feature=feature.id, field=key, rejected=value, proposed=value / 2))
        else:
            if not changes:
                return dict(
                    changes=[], plan=plan.model_dump(mode="json"), report=model.report, trials=[]
                )
            values = {f.id: f.args for f in candidate.features}
            notes = [
                f"Proposed {name}.{key} change from {old} to {values[name][key]} mm. Review before executing."
                for (name, key), old in changes.items()
            ]
            return _proposal(candidate, notes, trace)
