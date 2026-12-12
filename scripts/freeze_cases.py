"""Maintainer tool. Review all diffs against design intent before adopting new baselines."""

import json
from pathlib import Path

from opencad.ir import Plan
from opencad.mechanics import catalog

levels = {
    1: "flange",
    2: "spur_gear helical_gear ball_bearing bolt motor_housing",
    3: "planetary sheet_enclosure slider_crank",
    4: "robot_leg robot_arm centrifugal_pump",
    5: "engine roller_conveyor",
}
root = Path(__file__).resolve().parents[1] / "bench" / "cases"
root.mkdir(parents=True, exist_ok=True)
library = catalog()
for level, names in levels.items():
    for name in names.split():
        if name not in library:
            raise ValueError("missing generator " + name)
        entry = library[name]
        dims = entry["defaults"]
        c = entry["check"]
        plan = Plan(
            name=name,
            parameters=dims,
            features=[
                dict(
                    id="unit", op="mechanical", args={"kind": name, "params": {k: "=" + k for k in dims}}
                )
            ],
            checks=[
                dict(
                    component="unit." + c["component"],
                    metric=c["axis"],
                    target=c["size"],
                    tolerance=c["tolerance"],
                )
            ],
            exports=["step", "brep", "png"],
            assumptions=[
                "Reference geometry for regression only. No material or load rating specified.",
                entry["representation"],
            ],
        )
        case = dict(
            requirement=entry["description"],
            level=level,
            plan=plan.model_dump(mode="json"),
            change=entry["variant"],
            max_exchange_volume_error=0.0001
            if name in ("helical_gear", "bolt", "centrifugal_pump")
            else 0.00001,
        )
        (root / f"L{level}_{name}.json").write_text(json.dumps(case, indent=2) + "\n", encoding="utf-8")

# The linkage exercises the solver on semantic references independently of the library.
four_bar = Plan.model_validate_json((root.parents[1] / "examples/four_bar.json").read_bytes())
four_bar.exports = ["step", "brep", "png"]
linkage = dict(
    requirement=(
        "Planar parallelogram. Two 50 mm and two 20 mm links, 3 mm thick, 8 mm wide, "
        "4 mm through bores. Ground, input and return, and coupler occupy three layers "
        "with 1 mm gaps. Drive from 45 to 85 degrees. Solve the two passive bodies "
        "without residual freedom. Check all upper hole rims against the open branch."
    ),
    level=3,
    plan=four_bar.model_dump(mode="json"),
    change={"angle": 85},
    max_exchange_volume_error=0.00001,
)
(root / "L3_four_bar.json").write_text(json.dumps(linkage, indent=2) + "\n", encoding="utf-8")
