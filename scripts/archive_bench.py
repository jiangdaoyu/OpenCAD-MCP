"""Package a reviewed bench run as portable, small per-case archives."""

from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from hashlib import sha256
import argparse
import json

ROOT = Path(__file__).resolve().parents[1] / "bench"
FILES = (
    "model.step",
    "model.brep",
    "plan.json",
    "bom.csv",
    "report.json",
    "manifest.json",
    "front.png",
    "side.png",
    "top.png",
    "iso.png",
    "evidence.json",
    "variant.json",
    "variant-plan.json",
)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("run", type=Path)
    args = parser.parse_args()
    dest = ROOT / "reference"
    dest.mkdir(exist_ok=True)
    checksums = []
    summary = []
    data = []
    for case in sorted((ROOT / "cases").glob("L*.json")):
        name = case.stem
        folder = args.run / name
        e = json.loads((folder / "evidence.json").read_text())
        if not e["passed"] or e["case"] != name or not e["independent"]["passed"]:
            raise ValueError(name)
        if json.loads((folder / "plan.json").read_text()) != json.loads(case.read_text())["plan"]:
            raise ValueError("design mismatch")
        for item, digest in json.loads((folder / "manifest.json").read_text())["sha256"].items():
            if item not in FILES or sha256((folder / item).read_bytes()).hexdigest() != digest:
                raise ValueError("manifest mismatch")
        output = dest / (name + ".zip")
        with ZipFile(output, "w", compression=ZIP_DEFLATED, compresslevel=8) as z:
            for filename in FILES:
                z.write(folder / filename, filename)
            z.write(case, "case.json")
        checksums.append(sha256(output.read_bytes()).hexdigest() + "  " + output.name)
        n = sum(len(e["independent"][key]) for key in ("base", "variant"))
        summary.append(
            f"| [{name}](cases/{case.name}) | {e['solids']} | {n} | {e['checks'][0]['error']:.3g} | {e['exchange']['step']['volume_relative_error']:.3g} | {e['seconds']['total']:.2f} | [ZIP](reference/{output.name}) |"
        )
        data.append(e)
    (dest / "SHA256SUMS").write_text("\n".join(checksums) + "\n", encoding="ascii")
    (dest / "measurements.json").write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print("\n".join(summary))


if __name__ == "__main__":
    main()
