"""Verify finished CAD-Bench runs before publishing per-case reference archives."""

import argparse
import json
import math
import tempfile
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from opencad.ir import Plan

if __package__:
    from .bench import MOVING
else:
    from bench import MOVING

ROOT = Path(__file__).resolve().parents[1] / "bench"
MODEL_FILES = (
    "model.step",
    "model.brep",
    "plan.json",
    "bom.csv",
    "report.json",
    "front.png",
    "side.png",
    "top.png",
    "iso.png",
)
FILES = (
    *MODEL_FILES,
    "manifest.json",
    "evidence.json",
    "variant.json",
    "variant-plan.json",
    "case.json",
)
ARCHIVE_FILES = (*FILES, "run.sha256.json")


def _require(ok, reason):
    if not ok:
        raise ValueError(reason)


def _measurement(row):
    measured, target, tolerance = row["measured"], row["target"], row["tolerance"]
    error = abs(measured - target)
    _require(
        all(type(x) in (int, float) and math.isfinite(x) for x in (measured, target, tolerance))
        and row["passed"] is True
        and error == row["error"]
        and error <= tolerance,
        "failed or inconsistent measurement",
    )


def _report(report, plan):
    resolved = plan.resolved()
    _require(report["parameters"] == resolved.parameters, "report parameters differ from plan")
    _require(len(report["checks"]) == len(resolved.checks), "missing plan checks")
    for row, check in zip(report["checks"], resolved.checks, strict=True):
        _require(all(row[k] == v for k, v in check.model_dump().items()), "changed plan check")
        _measurement(row)
    total = report["total"]
    components = report["components"]
    _require(total["solids"] == sum(v["solids"] for v in components.values()), "solid count mismatch")
    for body in (total, *components.values()):
        _require(
            body["valid"] is True
            and body["solids"] > 0
            and math.isfinite(body["volume"])
            and body["volume"] > 0,
            "invalid solid report",
        )
    if plan.mates:
        result = report["mate_solution"]
        _require(result["rank"] == 12 and result["dof"] == 0, "unresolved linkage")
        return result["transforms"]
    return report["motion"]["unit"]


def _validate_evidence(case, spec, data):
    # The frozen spec includes the change request and tolerances, not only the
    # base model. Validate reports against resolved parameters and dimensions.
    plan = Plan.model_validate(spec["plan"])
    variant = plan.model_copy(deep=True)
    variant.parameters.update({k: float(v) for k, v in spec["change"].items()})
    if not plan.mates:
        variant.checks = []
    for name, expected in (("plan.json", plan), ("variant-plan.json", variant)):
        _require(json.loads(data[name]) == expected.model_dump(mode="json"), name + " mismatch")

    base = json.loads(data["report.json"])
    rebuilt = json.loads(data["variant.json"])
    motion, changed = _report(base, plan), _report(rebuilt, variant)
    e = json.loads(data["evidence.json"])
    independent = e["independent"]
    kind = "four_bar" if plan.mates else plan.features[0].args["kind"]
    _require(
        e["case"] == case.stem and e["passed"] is True and e["rebuilds"] == e["successes"] == 1,
        "incomplete run",
    )
    _require(independent["kind"] == kind and independent["passed"] is True, "independent checks failed")
    for stage in ("base", "variant"):
        _require(bool(independent[stage]), "empty independent checks")
        for row in independent[stage]:
            _measurement(row)

    _require(
        base["checks"] == e["checks"]
        and e["solids"] == base["total"]["solids"]
        and e["faces"] == base["total"]["faces"],
        "evidence differs from original report",
    )
    d = e["displacement"]
    distances = d["landmark_distance_mm"]
    _require(
        base["components"].keys() == rebuilt["components"].keys() == distances.keys()
        and d["added"] == d["removed"] == [],
        "changed component identities",
    )
    _require(
        e["geometry_changed"] is True
        and all(math.isfinite(v) and v >= 0 for v in distances.values())
        and max(distances.values()) > 1e-6,
        "no geometric change",
    )
    if kind in MOVING:
        _require(e["motion_ok"] is True and motion and changed and motion != changed, "missing motion")
    _require(
        e["collisions"]["interference"] == e["variant_interference"] == []
        and e["collisions"]["threshold_mm3"] == 1e-7,
        "interference check failed",
    )
    limit = plan.checks[0].tolerance
    for fmt in ("step", "brep"):
        row = e["exchange"][fmt]
        _require(
            row["passed"] is True
            and row["valid"] is True
            and row["solids"] == e["solids"]
            and 0 <= row["volume_relative_error"] <= spec["max_exchange_volume_error"]
            and row["placement_limit_mm"] == limit
            and 0 <= row["bounds_error_mm"] <= limit
            and 0 <= row["center_error_mm"] <= limit,
            fmt + " exchange mismatch",
        )
    return e


def validate_bundle(case: Path, data: dict[str, bytes]):
    """Use the same checks on a staged run and on a ZIP before external readback."""
    _require(set(data) == set(ARCHIVE_FILES) and all(data.values()), "incomplete archive")
    digests = {name: sha256(data[name]).hexdigest() for name in FILES}
    _require(json.loads(data["run.sha256.json"]) == digests, "run checksum mismatch")
    expected = {name: digests[name] for name in MODEL_FILES}
    _require(json.loads(data["manifest.json"])["sha256"] == expected, "model manifest mismatch")
    spec = json.loads(case.read_bytes())
    _require(json.loads(data["case.json"]) == spec, "frozen specification mismatch")
    return _validate_evidence(case, spec, data)


def archive(run: Path, root: Path):
    cases = sorted((root / "cases").glob("L*.json"))
    _require(cases, "no benchmark cases")
    checksums, summary, results = [], [], []
    # Read and hash each payload once. No published archive is replaced when
    # any design fails validation or compression, even the last one.
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        for case in cases:
            name = case.stem
            folder = run / name
            _require(not folder.is_symlink() and folder.is_dir(), "missing run: " + name)
            payload = {}
            for filename in ARCHIVE_FILES:
                path = folder / filename
                _require(not path.is_symlink() and path.is_file(), f"missing {name}/{filename}")
                payload[filename] = path.read_bytes()
            e = validate_bundle(case, payload)
            output = stage / (name + ".zip")
            with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=8) as z:
                for filename, content in payload.items():
                    z.writestr(filename, content)
            checksums.append(sha256(output.read_bytes()).hexdigest() + "  " + output.name)
            n = sum(len(e["independent"][key]) for key in ("base", "variant"))
            summary.append(
                f"| [{name}](cases/{case.name}) | {e['solids']} | {n} | {e['checks'][0]['error']:.3g} | {e['exchange']['step']['volume_relative_error']:.3g} | {e['seconds']['total']:.2f} | [ZIP](reference/{output.name}) |"
            )
            results.append(e)
        (stage / "measurements.json").write_text(
            json.dumps(results, indent=2, allow_nan=False) + "\n", encoding="utf-8"
        )
        index = stage / "SHA256SUMS"
        index.write_text("\n".join(checksums) + "\n", encoding="ascii")
        dest = root / "reference"
        dest.mkdir(exist_ok=True)
        for item in sorted(stage.iterdir()):
            if item != index:
                item.replace(dest / item.name)
        index.replace(dest / index.name)
    return summary


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    print("\n".join(archive(args.run, ROOT)))


if __name__ == "__main__":
    main()
