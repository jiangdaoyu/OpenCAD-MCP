"""Track standard hardware only through identity-preserving assembly operations."""

import csv


def hardware(plan, parts):
    features = {f.id: f for f in plan.features}
    joints = {}
    items = {}

    def collect(name, prefix):
        feature = features[name]
        if feature.op == "assembly":
            for child in feature.inputs:
                collect(child, prefix + "." + child)
        elif feature.op == "instance":
            collect(feature.inputs[0], prefix)
        elif feature.op == "mechanical" and feature.args["kind"] == "metric_joint":
            from .mechanics import fastener_schedule

            joint = fastener_schedule(feature.args.get("params", {}))
            joints[prefix] = {k: v for k, v in joint.items() if k != "items"}
            for item in joint["items"]:
                for suffix in item["components"]:
                    key = prefix + "." + suffix
                    if key not in parts:
                        raise ValueError(f"missing standard component {key}")
                    material = plan.material_for(key)
                    group = (
                        item["reference"],
                        item["designation"],
                        material.name,
                        material.density_kg_m3,
                    )
                    row = items.setdefault(
                        group,
                        dict(
                            reference=item["reference"],
                            designation=item["designation"],
                            kind=item["kind"],
                            material=material.name,
                            density_kg_m3=material.density_kg_m3,
                            quantity=0,
                            components=[],
                        ),
                    )
                    row["quantity"] += 1
                    row["components"].append(key)

    for root in plan.outputs or [plan.features[-1].id]:
        collect(root, root)
    if not items:
        return None
    return dict(
        joints=joints,
        items=list(items.values()),
        scope="Nominal envelopes. Check actual hole clearances, material grades and purchase specifications before ordering.",
    )


def write_schedule(data, path, safe_cell):
    fields = ("reference", "designation", "kind", "material", "density_kg_m3", "quantity", "components")
    with path.open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(fields)
        for item in data["items"]:
            row = item | dict(components=" ".join(item["components"]))
            out.writerow([safe_cell(row[k]) if isinstance(row[k], str) else row[k] for k in fields])
