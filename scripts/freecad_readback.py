"""Check self-generated reference STEP files in an operator-selected FreeCADCmd."""

import hashlib
import json
import os
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from opencad.freecad import _command

if __package__:
    from .archive_bench import ARCHIVE_FILES, validate_bundle
    from .bench import exchange_check
else:
    from archive_bench import ARCHIVE_FILES, validate_bundle
    from bench import exchange_check

ROOT = Path(__file__).resolve().parents[1] / "bench"
PROGRAM = """
from pathlib import Path
import json
import math
import FreeCAD as App
import Part

root=Path(__file__).resolve().parent
results={}
for p in sorted(root.glob("*.step")):
    shape=Part.read(str(p))
    # Ignore triangulation and per-face tolerance inflation. A compound may
    # lack CenterOfMass, so weight the global solid centroids by volume.
    b=shape.optimalBoundingBox(False,False)
    solids=shape.Solids
    weights=[s.Volume for s in solids]
    centres=[tuple(s.CenterOfMass) for s in solids]
    center=[math.fsum(w*c[i] for w,c in zip(weights,centres))/math.fsum(weights) for i in range(3)]
    results[p.stem]=dict(valid=shape.isValid(),solids=len(solids),volume_mm3=shape.Volume,
                         bounds_mm=[[b.XMin,b.YMin,b.ZMin],[b.XMax,b.YMax,b.ZMax]],center_mm=center)
(root/"actual.json").write_text(json.dumps(dict(version=list(App.Version())[:3],shapes=results),allow_nan=False))
"""


def _prepare(root, work):
    bundles = root / "reference"
    cases = sorted((root / "cases").glob("L*.json"))
    if not cases:
        raise RuntimeError("no cases")
    index = (bundles / "SHA256SUMS").read_text(encoding="ascii").splitlines()
    sha = {line.split()[1]: line.split()[0] for line in index}
    if len(sha) != len(index) or set(sha) != {p.stem + ".zip" for p in cases}:
        raise ValueError("checksum index differs from case set")
    targets = {}
    for case in cases:
        archive = bundles / (case.stem + ".zip")
        packed = archive.read_bytes()
        digest = hashlib.sha256(packed).hexdigest()
        if digest != sha[archive.name]:
            raise ValueError("bundle changed: " + archive.name)
        with ZipFile(BytesIO(packed)) as z:
            if sorted(z.namelist()) != sorted(ARCHIVE_FILES):
                raise ValueError("unexpected or duplicate archive entries")
            data = {name: z.read(name) for name in ARCHIVE_FILES}
        validate_bundle(case, data)
        targets[case.stem] = (
            json.loads(data["report.json"])["total"],
            json.loads(data["case.json"]),
            digest,
        )
        (work / (case.stem + ".step")).write_bytes(data["model.step"])
    return targets


def _compare(report, targets):
    if set(report["shapes"]) != set(targets):
        raise ValueError("FreeCAD output differs from requested case set")
    for key, (reference, spec, digest) in targets.items():
        row = report["shapes"][key]
        actual = {
            "volume": row["volume_mm3"],
            "center": row["center_mm"],
            "bounds": row["bounds_mm"],
            "valid": row["valid"],
            "solids": row["solids"],
        }
        row.update(exchange_check(reference, actual, spec))
        row.update(
            source_sha256=digest,
            expected_solids=reference["solids"],
            expected_volume_mm3=reference["volume"],
            expected_bounds_mm=reference["bounds"],
            expected_center_mm=reference["center"],
            limit=spec["max_exchange_volume_error"],
        )
    report["passed"] = bool(targets) and all(row["passed"] is True for row in report["shapes"].values())
    return report


def verify(root=None):
    command = _command()
    if not command:
        raise RuntimeError("Set OPENCAD_FREECAD_CMD to a trusted FreeCADCmd")
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        expected = _prepare(ROOT if root is None else root, work)
        script = work / "inspect_cases.py"
        script.write_text(PROGRAM, encoding="utf-8")
        env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "WINDIR", "LANG") if k in os.environ}
        for var in (
            "HOME",
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "TMP",
            "TMPDIR",
            "TEMP",
            "FREECAD_USER_HOME",
        ):
            env[var] = str(work)
        env.update(OMP_NUM_THREADS="1", PYTHONNOUSERSITE="1")
        subprocess.run(
            [str(command), str(script)],
            cwd=work,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            timeout=180,
            check=True,
        )
        actual = work / "actual.json"
        if not actual.is_file():
            raise RuntimeError("FreeCAD did not produce the required optimal bounds and mass properties")
        report = json.loads(actual.read_bytes())
    return _compare(report, expected)


if __name__ == "__main__":
    report = verify()
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["passed"] else 1)
