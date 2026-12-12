"""Headless requests. Geometry and external writers execute only inside a worker."""

import base64
import math
import re
from io import BytesIO

from .ir import EXPORT_FORMATS, Plan
from .store import Store
from .repair import repair

ALIASES = {
    "法兰": "flange",
    "齿轮": "spur_gear",
    "斜齿轮": "helical_gear",
    "行星齿轮": "planetary",
    "滚动轴承": "ball_bearing",
    "螺栓": "bolt",
    "螺栓连接": "metric_joint",
    "公制连接件": "metric_joint",
    "metric joint": "metric_joint",
    "螺母": "nut",
    "弹簧": "spring",
    "机械臂": "robot_arm",
    "发动机": "engine",
    "输送机": "roller_conveyor",
    "垫圈": "washer",
    "圆柱": "cylinder",
    "长方体": "box",
}
KEYS = {
    "外径": "outer",
    "内径": "bore",
    "孔径": "hole",
    "齿数": "teeth",
    "模数": "module",
    "半径": "radius",
    "长度": "length",
    "宽度": "width",
    "高度": "height",
    "厚度": "width",
    "节圆直径": "pcd",
    "夹紧厚度": "grip",
    "夹持厚度": "grip",
    "公称直径": "diameter",
}


def requirements(text):
    from .mechanics import catalog

    if len(text) > 16000:
        raise ValueError("description too long")
    names = {k: k for k in [*catalog(), "box", "cylinder"]} | ALIASES
    found = re.search("|".join(sorted(names, key=len, reverse=True)), text.lower())
    kind = names[found.group()] if found else None
    numeric_text = text
    params = {}
    if kind == "metric_joint":
        from .mechanics import fastener_catalog

        specs = list(
            re.finditer(
                r"(?<![a-z])m(\d+)(?:\s*[x×*]\s*(?:(\d+(?:\.\d+)?)\s*[x×*]\s*)?(\d+))?(?![.\d]|\s*[x×*])",
                text.lower(),
            )
        )
        if len(specs) > 1:
            raise ValueError("use a single fastener specification")
        if specs:
            spec = specs[0]
            diameter, pitch, length = spec.groups()
            reference = fastener_catalog().get("M" + diameter)
            if not reference or pitch and float(pitch) != reference["pitch"]:
                raise ValueError("choose a supported coarse thread diameter and pitch")
            params["diameter"] = float(diameter)
            if length:
                params["length"] = float(length)
            numeric_text = text[: spec.start()] + " " + text[spec.end() :]
    for k, v in re.findall(
        r"((?<![a-zA-Z_])[a-zA-Z][a-zA-Z_]{0,47}|" + "|".join(KEYS) + r")\s*[:=：]?\s*(-?\d+(?:\.\d+)?)",
        numeric_text,
    ):
        key = KEYS.get(k, k.lower())
        if key in params and params[key] != float(v):
            raise ValueError(f"conflicting values for {key}")
        params[key] = float(v)
    return dict(
        kind=kind,
        parameters=params,
        source=text,
        review=[
            "Confirm units (mm, degrees), datum, material and tolerances.",
            "Only explicit named numeric fields were extracted. Inspect all other text and reference images.",
        ],
    )


def reference(data, scale_mm, calibration, measurements):
    from PIL import Image

    if len(data) > 6000000:
        raise ValueError("image exceeds upload budget")
    with Image.open(BytesIO(base64.b64decode(data, validate=True)), formats=["PNG", "JPEG"]) as im:
        if im.width * im.height > 12000000:
            raise ValueError("image exceeds pixel budget")

        def span(line):
            a, b = line
            for x, y in (a, b):
                if not (0 <= x < im.width and 0 <= y < im.height):
                    raise ValueError("point outside image")
            return math.dist(a, b)

        if not 0 < scale_mm <= 1e6 or len(measurements) > 100:
            raise ValueError("invalid calibration or measurement budget")
        ratio = scale_mm / span(calibration)
        im.load()
        return dict(
            size=[im.width, im.height],
            mm_per_pixel=ratio,
            estimates_mm={k: span(v) * ratio for k, v in measurements.items()},
            assumptions=[
                "Orthographic projection and isotropic scale on the same plane. Pixel estimates require dimensional review."
            ],
        )


def create(kind, parameters, name="part"):
    from .mechanics import catalog

    assumptions = ["Material and tolerances unspecified. Confirm before fabrication."]
    if kind in ("box", "cylinder"):
        keys = {"box": {"length", "width", "height"}, "cylinder": {"radius", "height"}}[kind]
        if set(parameters) != keys:
            raise ValueError(f"expected {sorted(keys)}")
        values = parameters
        feature = dict(op=kind, args={k: "=" + k for k in values})
    else:
        item = catalog()[kind]
        values = item["defaults"] | parameters
        if set(parameters) - item["defaults"].keys():
            raise ValueError("unknown parameter")
        assumptions += [
            item["representation"],
            "Library defaults: " + ", ".join(sorted(values.keys() - parameters.keys())),
        ]
        feature = dict(op="mechanical", args=dict(kind=kind, params={k: "=" + k for k in values}))
    plan = Plan(
        name=name, parameters=values, features=[dict(id="unit", **feature)], assumptions=assumptions
    )
    plan.resolved()
    return plan.model_dump(mode="json")


def failure(e):
    return dict(
        code=type(e).__name__,
        feature=getattr(e, "feature", None),
        operation=getattr(e, "operation", None),
        message=str(e)[:1200],
    )


def dispatch(action, data, progress=None, root=None):
    if action == "capabilities":
        import cadquery

        from .features import operations
        from .freecad import available
        from .mechanics import catalog, fastener_catalog
        from .mates import CONSTRAINTS
        from .native import capabilities

        freecad = available()
        return dict(
            cadquery=cadquery.__version__,
            cad_ir=["1.0", "1.1"],
            mates=list(CONSTRAINTS),
            features=operations(),
            library=catalog(),
            fasteners=fastener_catalog(),
            reference_inputs={"dxf": ["LINE", "ARC", "CIRCLE", "LWPOLYLINE"], "plate": ["PNG", "JPEG"]},
            solidworks=capabilities(),
            freecad=freecad,
            export_formats=[fmt for fmt in EXPORT_FORMATS if fmt != "fcstd" or freecad],
            solvers=[],
        )
    if action == "create":
        return create(**data)
    if action == "requirements":
        return requirements(**data)
    if action == "reference":
        return reference(**data)
    if action == "dxf_profile":
        from .dxf import import_profile

        return import_profile(data)
    if action == "photo":
        from .photo import fit_plate

        return fit_plate(**data)
    store = Store(root)
    if action in ("validate", "execute", "diagnose", "repair"):
        from .engine import build

        plan = Plan.model_validate(data.pop("plan"))
        if action == "execute":
            return store.execute(plan=plan, progress=progress, **data)
        if action == "repair":
            return repair(plan, data.get("adjustment"))
        try:
            result = build(plan, progress, accept=False)
        except Exception as exc:
            if action != "diagnose":
                raise
            err = failure(exc)
            candidate = next((f for f in plan.features if f.id == err["feature"]), None)
            field = {"fillet": "radius", "chamfer": "length"}.get(err["operation"])
            value = candidate.args.get(field) if candidate and field else None
            return dict(valid=False, error=err, repairable=type(value) in (int, float) and value > 0)
        return dict(valid=all(c["passed"] for c in result.report["checks"]), report=result.report)
    project = data.pop("project")
    if action == "history":
        return store.history(project)
    if action == "move":
        return store.move(project, data["command"], data.get("name"), data.get("destination"))
    record = store.read(project, data.pop("revision", None))
    plan = Plan.model_validate(record["plan"])
    if action == "open":
        return record
    if action == "features":
        return dict(tree=record["report"]["features"], parameters=plan.parameters)
    if action == "verify":
        return dict(
            checks=record["report"]["checks"],
            overall=record["report"]["total"],
            mate_solution=record["report"].get("mate_solution"),
        )
    if action == "compare":
        from .analysis import compare, landmark_changes
        from .engine import build

        second = store.read(data["other"], data.get("other_revision"))
        return dict(
            delta=compare(record["report"], second["report"]),
            before=record["id"],
            after=second["id"],
            **landmark_changes(build(plan).parts, build(Plan.model_validate(second["plan"])).parts),
        )
    if action == "copy":
        return store.execute(data["target"], plan, create=True, progress=progress)
    if action == "rebuild":
        if set(data["parameters"]) - plan.parameters.keys():
            raise ValueError("unknown parameter")
        plan.parameters.update(data["parameters"])
        return store.execute(project, plan, expected=record["id"], progress=progress)
    from .analysis import interference, probe
    from .engine import build
    from .manufacture import package

    if action == "motion":
        key = data["parameter"]
        if key not in plan.parameters or not 2 <= len(data["values"]) <= 60:
            raise ValueError("invalid motion sweep")
        frames = []
        for i, v in enumerate(data["values"]):
            if progress:
                progress(i, len(data["values"]), key)
            plan.parameters[key] = v
            m = build(plan)
            frames.append(
                dict(
                    value=v,
                    centers={k: s["center"] for k, s in m.report["components"].items()},
                    kinematics=m.report["motion"],
                    mate_solution=m.report.get("mate_solution"),
                    **interference(m.parts, True),
                )
            )
        return dict(frames=frames)
    model = build(plan, progress)
    if action == "inspect":
        result = model.report
        if data.get("selector") is not None:
            result["probe"] = probe(model.parts[data["component"]], data["selector"], data.get("uv"))
        return result
    if action == "interference":
        return interference(model.parts, True)
    if action in ("export", "render"):
        previous = None
        if data.get("previous") is not None:
            previous = build(Plan.model_validate(store.read(project, data["previous"])["plan"])).parts
        formats = ["png"] if action == "render" else data.get("formats")
        with store.staging() as (folder, final):
            manifest = package(model, folder, formats, previous, width=data.get("width", 1600))
        return dict(
            directory=str(final),
            revision=record["id"],
            manifest=manifest,
            geometry=model.report["total"],
        )
    raise ValueError("unsupported command")
