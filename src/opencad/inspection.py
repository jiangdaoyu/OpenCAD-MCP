"""Export explicit CAD-IR checks against the placed model as a dimension inspection sheet."""

import csv
import json
import math
from pathlib import Path

from .analysis import inspect_parts
from .engine import Model
from .manufacture import safe_cell

UNITS = {
    "x": "mm",
    "y": "mm",
    "z": "mm",
    "diameter": "mm",
    "edge_length": "mm",
    "face_distance": "mm",
    "wall_chord": "mm",
    "area": "mm²",
    "face_area": "mm²",
    "volume": "mm³",
    "mass": "kg",
}


def _selector(value):
    return (
        ""
        if value is None
        else json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    )


def write_inspection(model: Model, path: Path) -> None:
    """Validate every row before writing. Preserve declaration order and unrounded report values."""
    plan = model.plan.resolved()
    if not plan.checks:
        raise ValueError("inspection requires at least one declared check")
    report = model.report
    if report.get("parameters") != plan.parameters or report["components"].keys() != model.parts.keys():
        raise ValueError("inspection report does not match the current model")
    # A changed target or stale model must not turn an old measurement into a fresh pass.
    checks = inspect_parts(model.parts, plan)["checks"]
    if report.get("checks") != checks:
        raise ValueError("inspection checks differ from the current placed geometry or plan")

    rows = []
    for index, (source, check) in enumerate(zip(model.plan.checks, checks, strict=True)):
        measured, target, tolerance = check["measured"], check["target"], check["tolerance"]
        deviation = measured - target
        if not all(math.isfinite(x) for x in (target, measured, deviation, tolerance)):
            raise ValueError("non-finite inspection value")
        rows.append(
            dict(
                model=plan.name,
                check_index=index,
                scope="component" if check["component"] else "total",
                component=check["component"] or "",
                metric=check["metric"],
                unit=UNITS[check["metric"]],
                target=target,
                measured=measured,
                deviation=deviation,
                error=check["error"],
                tolerance=tolerance,
                lower_limit=target - tolerance,
                upper_limit=target + tolerance,
                status="PASS" if check["passed"] else "FAIL",
                selector=_selector(check["selector"]),
                second=_selector(check["second"]),
                # Preserve formulas inside a JSON object so no expression starts a spreadsheet cell.
                source_check=source.model_dump_json(exclude_none=True),
            )
        )

    with path.open("x", encoding="utf-8", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(rows[0])
        for row in rows:
            out.writerow([safe_cell(x) if isinstance(x, str) else x for x in row.values()])
