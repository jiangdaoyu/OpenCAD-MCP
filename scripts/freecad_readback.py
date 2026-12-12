"""Verify the frozen self-generated STEP set in a separate, operator-selected FreeCADCmd."""

import hashlib
import json
from pathlib import Path
import subprocess
import tempfile
from zipfile import ZipFile
from opencad.freecad import _command

ROOT = Path(__file__).resolve().parents[1]
BUNDLES = ROOT / "bench" / "reference"
PROGRAM = """
from pathlib import Path
import json
import FreeCAD as App
import Part

root=Path(__file__).resolve().parent
results={}
for p in sorted(root.glob("*.step")):
    shape=Part.read(str(p))
    results[p.stem]=dict(valid=shape.isValid(),solids=len(shape.Solids),volume_mm3=shape.Volume)
(root/"actual.json").write_text(json.dumps(dict(version=list(App.Version())[:3],shapes=results),allow_nan=False))
"""


def verify():
    command = _command()
    if not command:
        raise RuntimeError("Set OPENCAD_FREECAD_CMD to a trusted FreeCADCmd")
    sha = {
        line.split()[1]: line.split()[0] for line in (BUNDLES / "SHA256SUMS").read_text().splitlines()
    }
    expected = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp).resolve()
        for p in sorted((ROOT / "bench" / "cases").glob("L*.json")):
            archive = BUNDLES / (p.stem + ".zip")
            if hashlib.sha256(archive.read_bytes()).hexdigest() != sha[archive.name]:
                raise ValueError("bundle changed")
            with ZipFile(archive) as z:
                shape = z.read("model.step")
                digest = json.loads(z.read("manifest.json"))["sha256"]["model.step"]
                if hashlib.sha256(shape).hexdigest() != digest:
                    raise ValueError("STEP changed")
                target = json.loads(z.read("report.json"))["total"]
                target["limit"] = json.loads(z.read("case.json"))["max_exchange_volume_error"]
                expected[p.stem] = target
                (work / (p.stem + ".step")).write_bytes(shape)
        if not expected:
            raise RuntimeError("no cases")
        script = work / "inspect_cases.py"
        script.write_text(PROGRAM, encoding="utf-8")
        import os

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
        report = json.loads((work / "actual.json").read_text())
    for key, reference in expected.items():
        row = report["shapes"][key]
        relative = abs(row["volume_mm3"] - reference["volume"]) / reference["volume"]
        row.update(
            expected_solids=reference["solids"],
            expected_volume_mm3=reference["volume"],
            volume_relative_error=relative,
            limit=reference["limit"],
            passed=bool(
                row["valid"] and row["solids"] == reference["solids"] and relative <= reference["limit"]
            ),
        )
    report["passed"] = all(row["passed"] for row in report["shapes"].values())
    return report


if __name__ == "__main__":
    report = verify()
    print(json.dumps(report, indent=2, allow_nan=False))
    raise SystemExit(0 if report["passed"] else 1)
