"""Evaluate CAD-IR into OCCT shapes, preserving component identities."""

import time
from dataclasses import dataclass

import cadquery as cq
from OCP.OSD import OSD_Parallel, OSD_ThreadPool

from .analysis import compound, inspect_parts
from .features import REGISTRY, rotate, translate
from .ir import Plan


def limit_kernel():
    OSD_Parallel.SetUseOcctThreads_s(True)
    pool = OSD_ThreadPool.DefaultPool_s(2)
    pool.SetNbDefaultThreadsToLaunch(min(2, pool.NbThreads()))


@dataclass
class Model:
    plan: Plan
    parts: dict[str, cq.Shape]
    report: dict


class FeatureError(ValueError):
    def __init__(self, f, exc):
        self.feature = f.id
        self.operation = f.op
        super().__init__(f"{f.id} ({f.op}): {exc}")


def joint_chains(parts, joints):
    by_child = {j.child: j for j in joints}
    if len(by_child) != len(joints) or not set(by_child) <= parts.keys():
        raise ValueError("unknown or duplicate joint child")
    chains = {}
    for key in parts:
        seen = set()
        name = key
        chain = []
        while name in by_child:
            if name in seen:
                raise ValueError("joint cycle")
            seen.add(name)
            j = by_child[name]
            if j.parent is not None and j.parent not in parts:
                raise ValueError("missing parent")
            if j.limits and not j.limits[0] <= j.value <= j.limits[1]:
                raise ValueError(f"joint {name} outside limits")
            if j.kind == "fixed" and j.value != 0:
                raise ValueError("fixed joint cannot move")
            if j.kind != "fixed" and not any(j.axis):
                raise ValueError("joint axis must be nonzero")
            chain.append(j)
            name = j.parent
        chains[key] = (name, chain)
    return chains


def place(parts, joints, origin, mates=()):
    chains = joint_chains(parts, joints)
    if mates:
        from .mates import solve

        return solve(parts, chains, mates, origin)
    for key, (_, chain) in chains.items():
        shape = parts[key]
        for j in chain:
            if j.kind == "revolute":
                shape = rotate(shape, j.value, j.axis, j.origin)
            elif j.kind == "prismatic":
                shape = translate(shape, cq.Vector(*j.axis).normalized() * j.value)
        parts[key] = shape.translate(origin) if any(origin) else shape


def instance(source, offset, angle=0, axis=(0, 0, 1), origin=(0, 0, 0)):
    return {k: rotate(s, angle, axis, origin).translate(offset) for k, s in source.items()}


def build(plan: Plan, progress=None, accept=True):
    limit_kernel()
    start = time.perf_counter()
    resolved = plan.resolved()
    tree = {}
    trace = []
    motion = {}

    def flatten(names):
        result = {}
        for name in names:
            for suffix, body in tree[name].items():
                key = name + ("." + suffix if suffix else "")
                if key in result:
                    raise ValueError("duplicated component")
                if len(result) >= 512:
                    raise ValueError("too many assembly members")
                result[key] = body
        return result

    for idx, f in enumerate(resolved.features):
        timestamp = time.perf_counter()
        if progress:
            progress(idx, len(resolved.features), f.id)
        meta = {}
        try:
            args = dict(f.args)
            if "datum" in args:
                if "origin" in args:
                    raise ValueError("specify datum or origin")
                args["origin"] = resolved.datums[args.pop("datum")]
            if f.op == "mechanical":
                from .mechanics import build as make
                from .mechanics import catalog, kinematics

                if f.inputs or set(args) - {"params", "kind"}:
                    raise ValueError("mechanical takes kind and params")
                kind = args["kind"]
                params = args.get("params", {})
                record = catalog()[kind]
                if set(params) - record["defaults"].keys():
                    raise ValueError("unknown mechanical parameter")
                values = record["defaults"] | params
                parts = make(kind, values)
                meta["representation"] = record["representation"]
                motion[f.id] = kinematics(kind, values)
            elif f.op == "assembly":
                if args:
                    raise ValueError("assembly takes only inputs")
                parts = flatten(f.inputs)
            elif f.op == "instance":
                (source,) = f.inputs
                parts = instance(tree[source], **args)
            else:
                inputs = [
                    compound(tree[i]) if len(tree[i]) != 1 else next(iter(tree[i].values()))
                    for i in f.inputs
                ]
                shape = REGISTRY[f.op](*inputs, **args)
                if f.op == "sketch":
                    shape, meta["constraint"] = shape
                parts = {"": shape}
            if not 1 <= len(parts) <= 512:
                raise ValueError("component count out of range")
            for s in parts.values():
                if s.isNull() or not s.Vertices() or not s.isValid():
                    raise ValueError("empty or invalid topology")
                if s.Solids() and s.Volume() <= 0:
                    raise ValueError("non-positive volume")
            tree[f.id] = parts
            trace.append(
                dict(id=f.id, op=f.op, inputs=f.inputs, seconds=time.perf_counter() - timestamp, **meta)
            )
        except Exception as e:
            raise FeatureError(f, e) from e
    out = flatten(resolved.outputs or [resolved.features[-1].id])
    if len(out) > 512:
        raise ValueError("too many outputs")
    if sum(len(shape.Solids()) for shape in out.values()) > 2048:
        raise ValueError("output exceeds solid budget")
    solution = place(out, resolved.joints, resolved.origin, resolved.mates)
    report = inspect_parts(out, resolved)
    if any(f.op == "mechanical" and f.args["kind"] == "metric_joint" for f in resolved.features):
        from .procurement import hardware

        schedule = hardware(resolved, out)
        if schedule:
            report["hardware"] = schedule
    if solution:
        report["mate_solution"] = solution
    report.update(
        features=trace,
        motion=motion,
        joint_dof=sum(j.kind != "fixed" for j in resolved.joints),
        elapsed_s=time.perf_counter() - start,
        parameters=resolved.parameters,
        assumptions=plan.assumptions,
    )
    failed = [c for c in report["checks"] if not c["passed"]]
    if failed and accept:
        raise ValueError(f"acceptance failed: {failed}")
    return Model(plan, out, report)
