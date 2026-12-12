"""Run frozen CAD-Bench specifications with an isolated process per design."""

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "bench" / "cases"
MOVING = {
    "four_bar",
    "planetary",
    "slider_crank",
    "centrifugal_pump",
    "robot_arm",
    "robot_leg",
    "engine",
    "roller_conveyor",
}


def exchange_check(base, stats, spec):
    """Detect rigid displacements even when count and volume are unchanged."""
    tolerance = spec["plan"]["checks"][0]["tolerance"]
    err = abs(stats["volume"] - base["volume"]) / base["volume"]
    mid = math.dist(stats["center"], base["center"])
    extent = max(
        abs(a - b)
        for actual, target in zip(stats["bounds"], base["bounds"], strict=True)
        for a, b in zip(actual, target, strict=True)
    )
    return dict(
        valid=stats["valid"],
        solids=stats["solids"],
        volume_relative_error=err,
        center_error_mm=mid,
        bounds_error_mm=extent,
        placement_limit_mm=tolerance,
        passed=stats["valid"]
        and stats["solids"] == base["solids"]
        and err <= spec["max_exchange_volume_error"]
        and mid <= tolerance
        and extent <= tolerance,
    )


def run_case(path, output):
    import cadquery as cq
    from bench_checks import evaluate
    from PIL import Image

    from opencad.analysis import interference, landmark_changes, metrics
    from opencad.engine import build
    from opencad.ir import Plan
    from opencad.manufacture import package, write_json

    out = output / path.stem
    out.mkdir(parents=True, exist_ok=False)
    spec = json.loads(path.read_text(encoding="utf-8"))
    plan = Plan.model_validate(spec["plan"])
    t = time.perf_counter()
    model = build(plan)
    base = model.report["total"]
    test = plan.model_copy(deep=True)
    test.parameters.update({k: float(v) for k, v in spec["change"].items()})
    if not plan.mates:
        test.checks = []
    variant = build(test)
    independent = evaluate(spec, model, variant)
    start = time.perf_counter()
    collisions = interference(model.parts, clearance=True)
    moved = interference(variant.parts)
    collision_s = time.perf_counter() - start
    manifest = package(model, out, width=1920)
    start = time.perf_counter()
    roots = cq.importers.importStep(str(out / "model.step")).vals()
    imported = cq.Compound.makeCompound(roots)
    brep = cq.Shape.importBrep(str(out / "model.brep"))
    checks = {}
    for name, shape in [("step", imported), ("brep", brep)]:
        checks[name] = exchange_check(base, metrics(shape), spec)
    exchange_s = time.perf_counter() - start
    for view in ("iso", "front", "side", "top"):
        with Image.open(out / (view + ".png")) as im:
            if im.size != (1920, 1440) or len(im.convert("RGB").resize((32, 32)).getcolors(1024)) < 4:
                raise ValueError(f"invalid view {view}")
    constraint_status = "analytic placement, no sketch DOF solver"
    if plan.mates:
        motion, changed = (item.report["mate_solution"] for item in (model, variant))
        if any(s["dof"] != 0 or s["rank"] != 12 for s in (motion, changed)):
            raise ValueError("linkage is not fully constrained")
        constraint_status = "two passive groups, rank 12, 0 remaining DOF at both driven positions"
        motion, changed = motion["transforms"], changed["transforms"]
    else:
        motion = model.report["motion"]["unit"]
        changed = variant.report["motion"]["unit"]
    displacement = landmark_changes(model.parts, variant.parts)
    geometry_changed = max(displacement["landmark_distance_mm"].values()) > 1e-6
    motion_ok = None
    if independent["kind"] in MOVING:
        motion_ok = bool(changed and motion and changed != motion and geometry_changed)
    passed = (
        independent["passed"]
        and base["valid"]
        and variant.report["total"]["valid"]
        and not displacement["added"]
        and not displacement["removed"]
        and geometry_changed
        and motion_ok is not False
        and all(i["passed"] for i in checks.values())
        and not collisions["interference"]
        and not moved["interference"]
    )
    evidence = dict(
        case=path.stem,
        passed=passed,
        solids=base["solids"],
        faces=base["faces"],
        checks=model.report["checks"],
        independent=independent,
        seconds=dict(
            build=model.report["elapsed_s"],
            rebuild=variant.report["elapsed_s"],
            pairs=collision_s,
            readback=exchange_s,
            total=time.perf_counter() - t,
            **manifest["seconds"],
        ),
        constraint_status=constraint_status,
        motion_ok=motion_ok,
        geometry_changed=geometry_changed,
        displacement=displacement,
        collisions=collisions,
        variant_interference=moved["interference"],
        exchange=checks,
        solidworks_comparison=None,
        rebuilds=1,
        successes=1,
    )
    write_json(out / "evidence.json", evidence)
    write_json(out / "variant.json", variant.report)
    write_json(out / "variant-plan.json", test.model_dump(mode="json"))
    write_json(out / "case.json", spec)
    if passed:
        digests = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(out.iterdir())}
        write_json(out / "run.sha256.json", digests)
    print(
        json.dumps(
            dict(
                case=path.stem,
                passed=passed,
                seconds=evidence["seconds"]["total"],
                solids=base["solids"],
            )
        ),
        flush=True,
    )
    return 0 if passed else 1


def main():
    p = argparse.ArgumentParser()
    p.add_argument("pattern", nargs="?", default="L*")
    p.add_argument("--output", type=Path, default=ROOT / "artifacts" / "bench")
    p.add_argument("--single", type=Path)
    args = p.parse_args()
    if args.single:
        return run_case(args.single, args.output)
    cases = sorted(CASES.glob(args.pattern + ".json"))
    if not cases:
        p.error("no cases matched")
    if any((args.output / path.stem).exists() for path in cases):
        p.error("case folder exists, choose a fresh --output directory for this run")
    count = 0
    env = os.environ | dict(
        OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1", VECLIB_MAXIMUM_THREADS="1", NUMBA_NUM_THREADS="1"
    )
    for path in cases:
        print("Running", path.stem, flush=True)
        try:
            rc = subprocess.run(
                [sys.executable, __file__, "--single", str(path), "--output", str(args.output)],
                env=env,
                timeout=420,
                check=False,
            ).returncode
        except subprocess.TimeoutExpired:
            rc = 124
        if rc:
            print("FAILED", path.stem, rc, flush=True)
        else:
            count += 1
    print(f"{count}/{len(cases)} accepted")
    return int(count != len(cases))


if __name__ == "__main__":
    raise SystemExit(main())
