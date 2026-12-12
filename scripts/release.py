"""Build and inspect publishable files locally. Never upload or tag."""

import hashlib
import subprocess
import sys
import tarfile
from pathlib import Path
from zipfile import ZipFile
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "dist"


def run(*args):
    subprocess.run([sys.executable, "-m", *args], cwd=ROOT, check=True)


def audit(names):
    for name in names:
        if set(Path(name).parts) & {".env", ".git", ".venv", ".serena", "__pycache__", "artifacts"}:
            raise ValueError("private build input " + name)
        if name.lower().endswith(
            (".key", ".pem", ".p12", ".db", ".sldprt", ".sldasm", ".slddrw", ".pyc")
        ):
            raise ValueError("forbidden release member " + name)


def main():
    run("ruff", "check", "src", "scripts", "tests")
    run("pytest", "-q", "-rs")
    OUT.mkdir(exist_ok=True)
    with TemporaryDirectory() as temp:
        run("build", "--no-isolation", "--outdir", temp)
        (wheel,) = Path(temp).glob("*.whl")
        (sdist,) = Path(temp).glob("*.tar.gz")
        with ZipFile(wheel) as z:
            names = z.namelist()
            audit(names)
            for asset in ["viewer.html", "viewer.css", "viewer.js", "three.min.js", "THREE-LICENSE.txt"]:
                if "opencad/viewer/" + asset not in names:
                    raise ValueError("missing asset " + asset)
            for legal in ["LICENSE", "THIRD_PARTY_NOTICES"]:
                if not any(n.endswith("/" + legal) for n in names):
                    raise ValueError("missing " + legal)
        with tarfile.open(sdist) as t:
            audit(t.getnames())
        checks = []
        for artifact in (wheel, sdist):
            data = artifact.read_bytes()
            (OUT / artifact.name).write_bytes(data)
            checks.append(hashlib.sha256(data).hexdigest() + "  " + artifact.name)
        (OUT / "SHA256SUMS").write_text("\n".join(checks) + "\n", encoding="ascii")
        print(*checks, sep="\n")


if __name__ == "__main__":
    main()
