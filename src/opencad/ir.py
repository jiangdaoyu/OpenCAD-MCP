"""CAD-IR 1.0 and 1.1. Units are mm, degrees and kg. No Python evaluation."""

import ast
import math
import operator
from typing import Annotated, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

Id = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")]
Vector = tuple[float, float, float]
ExportFormat = Literal[
    "step", "brep", "iges", "3mf", "stl", "drawing", "dxf", "viewer", "png", "fcstd", "inspection"
]
EXPORT_FORMATS = get_args(ExportFormat)
OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def bounded(x):
    if type(x) not in (float, int) or not math.isfinite(x) or abs(x) > 1e12:
        raise ValueError("expected finite number in ±1e12")
    return float(x)


def expression(value, env):
    if not isinstance(value, str):
        return bounded(value)
    if not value.startswith("=") or len(value) > 192:
        raise ValueError("numeric expressions start with = and have at most 192 characters")
    tree = ast.parse(value[1:].strip(), mode="eval")
    if len(list(ast.walk(tree))) > 80:
        raise ValueError("expression too complex")

    def visit(n):
        if isinstance(n, ast.Constant):
            return bounded(n.value)
        if isinstance(n, ast.Name):
            if n.id not in env:
                raise ValueError(f"unknown or forward parameter {n.id}")
            return env[n.id]
        if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
            return visit(n.operand) * (-1 if isinstance(n.op, ast.USub) else 1)
        if isinstance(n, ast.BinOp) and type(n.op) in OPS:
            return bounded(OPS[type(n.op)](visit(n.left), visit(n.right)))
        raise ValueError("only numbers, parameters, parentheses and + - * / allowed")

    return visit(tree.body)


def resolve_data(data, env):
    if isinstance(data, dict):
        return {k: resolve_data(v, env) for k, v in data.items()}
    if isinstance(data, list):
        return [resolve_data(x, env) for x in data]
    if isinstance(data, str) and data.startswith("="):
        return expression(data, env)
    if type(data) in (float, int):
        bounded(data)
    return data


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class Material(Strict):
    name: str = Field(default="unspecified", max_length=120)
    density_kg_m3: float | None = Field(default=None, gt=0, le=100000)


class Feature(Strict):
    id: Id
    op: Id
    inputs: list[Id] = Field(default_factory=list, max_length=128)
    args: dict[str, JsonValue] = Field(default_factory=dict)


class Check(Strict):
    component: str | None = None
    metric: Literal[
        "x",
        "y",
        "z",
        "volume",
        "area",
        "mass",
        "diameter",
        "face_area",
        "edge_length",
        "face_distance",
        "wall_chord",
    ]
    selector: dict[str, JsonValue] | None = None
    second: dict[str, JsonValue] | None = None
    target: float | str
    tolerance: float = Field(ge=0)

    @model_validator(mode="after")
    def selection(self):
        local = self.metric in {"diameter", "face_area", "edge_length", "face_distance", "wall_chord"}
        if (self.selector is not None) != local or (self.second is not None) != (
            self.metric == "face_distance"
        ):
            raise ValueError("provide selector for local checks and second for face_distance")
        return self


class Joint(Strict):
    child: str
    parent: str | None = None
    kind: Literal["fixed", "revolute", "prismatic"]
    origin: Vector = (0, 0, 0)
    axis: Vector = (0, 0, 1)
    value: float | str = 0.0
    limits: tuple[float, float] | None = None


class Anchor(Strict):
    """An assembly reference on the rest-pose B-Rep or a local design point."""

    component: str = Field(min_length=1, max_length=512)
    entity: Literal["face", "edge", "vertex", "datum"] = "face"
    selector: dict[str, JsonValue] | None = None
    point: tuple[float | str, float | str, float | str] | Id | None = None
    direction: Vector | None = None

    @model_validator(mode="after")
    def geometry(self):
        if self.entity == "datum":
            if self.selector is not None or self.point is None:
                raise ValueError("a datum uses point, optional direction and no selector")
        elif self.selector is None or self.point is not None or self.direction is not None:
            raise ValueError("geometric anchors require only a semantic selector")
        return self


class Mate(Strict):
    id: Id
    kind: Literal[
        "coincident",
        "distance",
        "on_plane",
        "on_axis",
        "concentric",
        "plane",
        "parallel",
        "perpendicular",
        "angle",
    ]
    a: Anchor
    b: Anchor
    value: float | str = 0.0
    alignment: Literal["nearest", "same", "opposite"] = "nearest"
    tolerance_mm: float = Field(default=1e-5, gt=0, le=0.1)
    tolerance_deg: float = Field(default=1e-5, gt=0, le=0.1)

    @model_validator(mode="after")
    def semantics(self):
        if self.a.component == self.b.component:
            raise ValueError("a mate must link two different components")
        if self.alignment != "nearest" and self.kind not in ("plane", "concentric", "parallel"):
            raise ValueError("alignment applies only to plane, concentric or parallel")
        if isinstance(self.value, float):
            if self.kind == "angle" and not 0 < self.value < 180:
                raise ValueError("angle must lie between 0 and 180 degrees, use parallel at endpoints")
            if self.kind == "distance" and self.value <= 0:
                raise ValueError("distance must be positive, use coincident for zero")
            if self.kind not in ("distance", "angle", "plane", "on_plane") and self.value:
                raise ValueError("mate does not accept a dimension")
        return self


class Plan(Strict):
    version: Literal["1.0", "1.1"] = "1.0"
    name: Id
    units: Literal["mm"] = "mm"
    origin: Vector = (0, 0, 0)
    datums: dict[Id, Vector] = Field(default_factory=dict)
    parameters: dict[Id, float | str] = Field(default_factory=dict, max_length=256)
    features: list[Feature] = Field(min_length=1, max_length=256)
    outputs: list[Id] = Field(default_factory=list, max_length=128)
    material: Material = Field(default_factory=Material)
    component_materials: dict[Annotated[str, Field(min_length=1, max_length=512)], Material] = Field(
        default_factory=dict,
        max_length=512,
        exclude_if=lambda items: not items,
        description="CAD-IR 1.1. Complete material replacements keyed by final component name.",
    )
    checks: list[Check] = Field(default_factory=list, max_length=256)
    joints: list[Joint] = Field(default_factory=list, max_length=256)
    mates: list[Mate] = Field(default_factory=list, max_length=128, exclude_if=lambda items: not items)
    assumptions: list[str] = Field(default_factory=list, max_length=128)
    manufacturing: dict[str, JsonValue] = Field(default_factory=dict)
    exports: list[ExportFormat] = Field(default_factory=lambda: ["step", "brep"])

    @model_validator(mode="after")
    def topology(self):
        if self.component_materials and self.version == "1.0":
            raise ValueError("component_materials require CAD-IR 1.1")
        if self.mates and self.version == "1.0":
            raise ValueError("mates require CAD-IR 1.1")
        if len({m.id for m in self.mates}) != len(self.mates):
            raise ValueError("duplicate mate id")
        seen = set()
        for f in self.features:
            if f.id in seen or not set(f.inputs) <= seen:
                raise ValueError(f"{f.id}: duplicate id or unknown dependency")
            seen.add(f.id)
        if not set(self.outputs) <= seen or len(set(self.outputs)) != len(self.outputs):
            raise ValueError("unknown or duplicate output")
        if len(self.model_dump_json()) > 512000:
            raise ValueError("plan too large")
        return self

    def material_for(self, component: str) -> Material:
        """A component's entire material record replaces the assembly default."""
        return self.component_materials.get(component, self.material)

    def resolved(self):
        env = {}
        pending = dict(self.parameters)
        while pending:
            before = len(pending)
            for k, v in list(pending.items()):
                try:
                    env[k] = expression(v, env)
                except ValueError as exc:
                    if "forward parameter" in str(exc):
                        continue
                    raise
                del pending[k]
            if len(pending) == before:
                raise ValueError(f"undefined or cyclic parameters {list(pending)}")
        data = self.model_dump(mode="json")
        data["parameters"] = env
        for feature in data["features"]:
            feature["args"] = resolve_data(feature["args"], env)
        for check in data["checks"]:
            check["target"] = expression(check["target"], env)
            for key in ("selector", "second"):
                check[key] = resolve_data(check[key], env)
        for joint in data["joints"]:
            joint["value"] = expression(joint["value"], env)
        if self.mates:
            data["mates"] = resolve_data(data["mates"], env)
            for mate in data["mates"]:
                mate["value"] = bounded(mate["value"])
                for key in ("a", "b"):
                    ref = mate[key]
                    if isinstance(ref["point"], str):
                        if ref["point"] not in self.datums:
                            raise ValueError(f"unknown datum {ref['point']}")
                        ref["point"] = self.datums[ref["point"]]
                    elif ref["point"] is not None:
                        ref["point"] = [bounded(coord) for coord in ref["point"]]
        data["manufacturing"] = resolve_data(data["manufacturing"], env)
        return Plan.model_validate(data)
