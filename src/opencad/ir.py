"""CAD-IR 1.0. Units are mm, degrees and kg. No Python evaluation."""

import ast
import math
import operator
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

Id = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,47}$")]
Vector = tuple[float, float, float]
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


class Plan(Strict):
    version: Literal["1.0"] = "1.0"
    name: Id
    units: Literal["mm"] = "mm"
    origin: Vector = (0, 0, 0)
    datums: dict[Id, Vector] = Field(default_factory=dict)
    parameters: dict[Id, float | str] = Field(default_factory=dict, max_length=256)
    features: list[Feature] = Field(min_length=1, max_length=256)
    outputs: list[Id] = Field(default_factory=list, max_length=128)
    material: Material = Field(default_factory=Material)
    checks: list[Check] = Field(default_factory=list, max_length=256)
    joints: list[Joint] = Field(default_factory=list, max_length=256)
    assumptions: list[str] = Field(default_factory=list, max_length=128)
    manufacturing: dict[str, JsonValue] = Field(default_factory=dict)
    exports: list[
        Literal["step", "brep", "iges", "3mf", "stl", "drawing", "dxf", "viewer", "png", "fcstd"]
    ] = Field(default_factory=lambda: ["step", "brep"])

    @model_validator(mode="after")
    def topology(self):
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
        data["manufacturing"] = resolve_data(data["manufacturing"], env)
        return Plan.model_validate(data)
