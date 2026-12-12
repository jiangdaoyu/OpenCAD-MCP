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
    5: "engine",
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
