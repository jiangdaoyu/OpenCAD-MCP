"""Validate the supported CAD-IR subset before allocating a COM worker."""

from typing import Annotated, Literal

from pydantic import Field, TypeAdapter

from opencad.ir import Plan

from .profile import arc_geometry, positive_arc_loop, revolve_side
from .protocol import FORMATS, Message, Options, Revise, Submit

Positive = Annotated[float, Field(gt=0, le=1e6)]
Coordinate = Annotated[float, Field(ge=-1e6, le=1e6)]
Point = Annotated[list[Coordinate], Field(min_length=2, max_length=2)]


class Box(Message):
    length: Positive
    width: Positive
    height: Positive


class Cylinder(Message):
    radius: Positive
    height: Positive


class Circle(Message):
    kind: Literal["circle"]
    center: Point
    radius: Positive


class Rectangle(Message):
    kind: Literal["rectangle"]
    origin: Point
    width: Positive
    height: Positive


class Segment(Message):
    kind: Literal["line"]
    start: Point
    end: Point


class Arc(Message):
    kind: Literal["arc"]
    start: Point
    mid: Point
    end: Point


class Polygon(Message):
    kind: Literal["polygon"]
    points: list[Point] = Field(min_length=3, max_length=128)


class Ellipse(Message):
    kind: Literal["ellipse"]
    center: Point
    rx: Positive
    ry: Positive


class Sketch(Message):
    origin: list[Coordinate] = Field(default_factory=lambda: [0.0, 0.0, 0.0], min_length=3, max_length=3)
    plane: Literal["XY"] = "XY"
    entities: list[
        Annotated[Circle | Rectangle | Ellipse | Polygon | Segment | Arc, Field(discriminator="kind")]
    ] = Field(min_length=1, max_length=128)


class Extrude(Message):
    height: Positive
    direction: list[Coordinate] | None = Field(default=None, min_length=3, max_length=3)


class Revolve(Message):
    start: list[Coordinate] = Field(min_length=3, max_length=3)
    end: list[Coordinate] = Field(min_length=3, max_length=3)
    angle: float = Field(default=360.0, ge=-360, le=360)


class Translate(Message):
    offset: list[Coordinate] = Field(min_length=3, max_length=3)


specs = {
    "box": (0, Box),
    "cylinder": (0, Cylinder),
    "sketch": (0, Sketch),
    "extrude": (1, Extrude),
    "revolve": (1, Revolve),
    "translate": (1, Translate),
    "instance": (1, Translate),
    "assembly": (None, Message),
    "cut": (2, Message),
    "fuse": (2, Message),
    "intersect": (2, Message),
}


def compile_plan(msg: Submit) -> dict:
    if msg.plan.get("component_materials"):
        raise ValueError("Native SOLIDWORKS does not translate component_materials")
    if msg.plan.get("mates"):
        raise ValueError("Native mates require explicit translation")
    plan = Plan.model_validate(msg.plan).resolved()
    options = msg.options
    formats = options.formats if options.formats is not None else plan.exports
    unsupported = sorted(set(formats) - set(FORMATS))
    if unsupported:
        raise ValueError(
            f"Unsupported SOLIDWORKS exports {unsupported}. Supply an explicit options.formats"
        )
    if plan.joints or plan.manufacturing:
        raise ValueError("Native joints and manufacturing rules require explicit translation")
    outputs = plan.outputs or [plan.features[-1].id]
    if len(outputs) > 32:
        raise ValueError("At most 32 native components per job")
    if len(outputs) > 1 and ("slddrw" in formats or "bmp" in formats) and "sldasm" not in formats:
        raise ValueError("A multi-part drawing or screenshot requires sldasm")
    is_surface = options.feature == "surface"
    for check in plan.checks:
        if check.selector is not None:
            raise ValueError("Local face/edge acceptance requires the independent backend")
        if is_surface and check.metric in ("volume", "mass"):
            raise ValueError("Surface area and extent checks only")
        if check.metric == "mass" and plan.material.density_kg_m3 is None:
            raise ValueError("Native mass checks require explicit density")
    nodes = {}
    for f in plan.features:
        if f.op not in specs:
            raise ValueError(f"Unsupported SOLIDWORKS feature: {f.op}")
        arity, spec = specs[f.op]
        if f.op == "assembly" and (not f.inputs or "sldasm" not in formats):
            raise ValueError("Native assembly requires component inputs and sldasm")
        if arity is not None and len(f.inputs) != arity:
            raise ValueError(f"Expected {arity} inputs for {f.op}")
        raw = dict(f.args)
        if f.op == "sketch" and "datum" in raw:
            if "origin" in raw or raw["datum"] not in plan.datums:
                raise ValueError("Expected one existing sketch datum")
            raw["origin"] = list(plan.datums[raw.pop("datum")])
        args = spec.model_validate(raw).model_dump()
        if f.op == "sketch":
            args["entities"] = [
                arc_geometry(item) if item["kind"] == "arc" else item for item in args["entities"]
            ]
        if f.op in ("extrude", "revolve"):
            if nodes[f.inputs[0]]["op"] != "sketch":
                raise ValueError(f"Native {f.op} requires an XY sketch")
        elif any(nodes[k]["op"] == "sketch" for k in f.inputs):
            raise ValueError("Native sketches can only feed an extrusion or revolution")
        if f.op == "extrude":
            entities = nodes[f.inputs[0]]["args"]["entities"]
            if args["direction"] is not None:
                if args["direction"] != [0, 0, 1]:
                    raise ValueError("Native extrusion only accepts direction [0,0,1]")
            elif any(e["kind"] == "arc" for e in entities) and not positive_arc_loop(entities):
                raise ValueError(
                    "Ambiguous or negative arc loop normal. Specify direction [0,0,1] for +Z"
                )
        if f.op == "revolve":
            if options.feature != "solid" or args["angle"] == 0:
                raise ValueError("Native revolve requires solid mode and a nonzero angle")
            sketch = nodes[f.inputs[0]]["args"]
            args["side"] = revolve_side(sketch["entities"], sketch["origin"], args["start"], args["end"])
        nodes[f.id] = {"id": f.id, "op": f.op, "args": args, "inputs": f.inputs}

    # Lower transformations into profile offsets. Bound work even for a DAG with heavy reuse.
    count = 0
    used = set()
    coord = TypeAdapter(Coordinate)

    def lower(key, xyz):
        nonlocal count
        count += 1
        if count > 256:
            raise ValueError("Native expansion exceeds 256 nodes")
        used.add(key)
        node = nodes[key]
        op, args, inputs = node["op"], node["args"], node["inputs"]
        if op == "sketch":
            raise ValueError("A standalone sketch has no native body")
        if op == "assembly":
            raise ValueError("An assembly cannot act as a solid operand")
        if op in ("translate", "instance"):
            delta = [coord.validate_python(a + b) for a, b in zip(xyz, args["offset"])]
            return lower(inputs[0], delta)
        if op in ("cut", "fuse", "intersect"):
            if options.feature in ("sheet_base", "surface"):
                raise ValueError("No booleans on native sheet bases or surfaces")
            return {"op": op, "id": key, "children": [lower(n, xyz) for n in inputs]}
        if op == "box":
            profile = [
                {"kind": "rectangle", "origin": [0, 0], "width": args["length"], "height": args["width"]}
            ]
        elif op == "cylinder":
            profile = [{"kind": "circle", "center": [0, 0], "radius": args["radius"]}]
        else:
            used.add(inputs[0])
            sketch = nodes[inputs[0]]["args"]
            profile = sketch["entities"]
            offset = [coord.validate_python(a + b) for a, b in zip(xyz, sketch["origin"])]
            if op == "revolve":
                if offset[2] != 0:
                    raise ValueError("Native revolve must lie on XY at Z=0 after placement")
                # The IR axis is in design coordinates, independent of the sketch datum.
                axis = [
                    [coord.validate_python(a + b) for a, b in zip(xyz, args[point])]
                    for point in ("start", "end")
                ]
                return {
                    "op": "revolve",
                    "id": key,
                    "profile": profile,
                    "offset": offset,
                    "axis": axis,
                    "angle": args["angle"],
                    "side": args["side"],
                }
            xyz = offset
        if options.feature == "sheet_base" and xyz[2] != 0:
            raise ValueError("Native sheet bases must start on XY")
        return {
            "op": "extrude",
            "id": key,
            "profile": profile,
            "offset": list(xyz),
            "height": args["height"],
        }

    parts = {}

    def component(key, label, xyz):
        nonlocal count
        node = nodes[key]
        if node["op"] == "assembly":
            count += 1
            if count > 256:
                raise ValueError("Native expansion exceeds 256 nodes")
            used.add(key)
            for child in node["inputs"]:
                component(child, label + "." + child, xyz)
        elif node["op"] == "instance":
            count += 1
            used.add(key)
            delta = [coord.validate_python(a + b) for a, b in zip(xyz, node["args"]["offset"])]
            component(node["inputs"][0], label, delta)
        else:
            if label in parts or len(parts) >= 32:
                raise ValueError("Expected up to 32 distinct native components")
            parts[label] = lower(key, xyz)

    for key in outputs:
        component(key, key, [coord.validate_python(v) for v in plan.origin])
    for check in plan.checks:
        if check.component is not None and check.component not in parts:
            raise ValueError("Native checks must reference a selected output")
    if unused := set(nodes) - used:
        raise ValueError(f"Unused native features: {sorted(unused)}")
    notes = [
        "Native sketches remain editable and may be underconstrained.",
        "Resolved parameters are copied as global values; regenerate from CAD-IR to update geometry.",
    ]
    if any(f.op in ("instance", "assembly") for f in plan.features):
        notes.append("Assembly tree flattened to independent fixed parts in world coordinates.")
    if plan.datums:
        notes.append("Named datum positions are baked into sketches, without linked reference features.")
    if options.formats is not None:
        notes.append(f"options.formats overrides plan.exports {plan.exports}.")
    if options.feature != "solid":
        notes.append(f"Explicit native conversion to {options.feature}; geometry may differ.")
    if plan.material.density_kg_m3:
        notes.append("Reported mass uses CAD-IR density, independent of the material database.")
    return {
        "parts": parts,
        "formats": formats,
        "options": options.model_dump(),
        "parameters": plan.parameters,
        "checks": [c.model_dump() for c in plan.checks],
        "material": plan.material.model_dump(),
        "notes": notes,
    }


def verify(spec: dict, measurements: dict) -> list:
    """Use the same units as CAD-IR. Totals sum component areas and volumes, including overlap."""
    results = []
    for check in spec["checks"]:
        key = check["component"]
        items = [measurements[key]] if key else list(measurements.values())
        metric = check["metric"]
        if metric in ("x", "y", "z"):
            axis = "xyz".index(metric)
            actual = max(s["max"][axis] for s in items) - min(s["min"][axis] for s in items)
        else:
            actual = sum(s[metric] for s in items)
        results.append(
            {
                **check,
                "measured": actual,
                "error": abs(actual - check["target"]),
                "passed": abs(actual - check["target"]) <= check["tolerance"],
            }
        )
    return results


def compile_revision(msg: Revise, source: dict) -> dict:
    """Only the completed job supplies the trusted feature and part inventory."""
    if source.get("native_mode") != "solid":
        raise ValueError("Only native solid part outputs can be revised")
    if len(source["measurements"]) <= msg.part:
        raise ValueError("Part not present in native manifest")
    component = list(source["measurements"])[msg.part]
    items = [{**item, "part": 0} for item in source["features"] if item.get("part") == msg.part]
    available = {item["native"]: item["edits"] for item in items if item.get("edits")}
    for field, changes in (("depth_mm", msg.depths_mm), ("radius_mm", msg.radii_mm)):
        if any(field not in available.get(key, ()) for key in changes):
            raise ValueError(f"Unknown feature or unsupported {field} edit")
    density = source.get("density_kg_m3")
    if not density and any(c.metric == "mass" for c in msg.checks):
        raise ValueError("A mass check requires density on the source plan")
    return {
        "revise": msg.model_dump(exclude={"session", "checks", "request_id"}),
        "features": items,
        "parts": {component: None},
        "options": Options().model_dump(),
        "formats": ["sldprt", "step"],
        "checks": [{"component": component, **c.model_dump()} for c in msg.checks],
        "material": {"density_kg_m3": density},
        "notes": [
            "Native copy only. CAD-IR expressions and global equation snapshots do not track these edits.",
            "Only the selected configuration was verified. Geometry edits may affect other configurations.",
            "The supplied revision checks replace the original acceptance checks for this part.",
        ],
    }
