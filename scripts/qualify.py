"""Collect a fresh local headless run or compare three independently measured platforms."""

import argparse
import contextlib
import csv
import importlib.metadata
import io
import json
import math
import os
import platform
import re
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
import xml.etree.ElementTree as ET
from hashlib import sha256
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from packaging.requirements import Requirement

from opencad.ir import Plan

if __package__:
    from .archive_bench import ARCHIVE_FILES, validate_bundle
else:
    from archive_bench import ARCHIVE_FILES, validate_bundle

ROOT = Path(__file__).resolve().parents[1]
SOURCES = (
    "src",
    "scripts",
    "tests",
    "examples",
    "bench/cases",
    ".github/workflows/ci.yml",
    "pyproject.toml",
    "uv.lock",
)
PLATFORMS = {
    "macos-arm64": ("Darwin", "arm64"),
    "windows-x64": ("Windows", "amd64"),
    "linux-x64": ("Linux", "x86_64"),
}
WHEEL_FILES = {"model.step", "model.brep", "plan.json", "report.json", "bom.csv", "inspection.csv"}
TOOLS = (
    "diagnose_model_failure",
    "repair_model",
    "validate_modeling_plan",
    "execute_modeling_plan",
    "manage_project",
    "inspect_feature_tree",
    "sample_motion",
    "render_multiview",
    "rebuild",
    "inspect_geometry",
    "verify_dimensions",
    "check_assembly_interference",
    "compare_models",
    "export_manufacturing_package",
)


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def encode(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def digest(data):
    return sha256(data).hexdigest()


def hashes(files):
    return {name: digest(data) for name, data in files.items()}


def read(path, since=0):
    require(path.is_file() and not path.is_symlink(), f"missing regular file {path.name}")
    require(path.stat().st_mtime_ns >= since, f"stale evidence {path.name}")
    data = path.read_bytes()
    require(data, f"empty file {path.name}")
    return data


def source():
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT).decode("utf-8")

    files = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "--", *SOURCES)
    # Compare actual checkout bytes, including non-ignored new files. Accommodate
    # Git's platform-specific text checkout without hashing absolute paths.
    entries = {}
    for name in filter(None, files.split("\0")):
        data = read(ROOT / name)
        entries[name] = digest(data if b"\0" in data else data.replace(b"\r\n", b"\n"))
    require(entries and "uv.lock" in entries, "missing source tree")
    return dict(
        commit=git("rev-parse", "--verify", "HEAD").strip(),
        dirty=bool(git("status", "--porcelain", "--", *SOURCES)),
        files=len(entries),
        sha256=digest(encode(entries)),
    )


def normalize(name):
    return re.sub("[-_.]+", "-", name).lower()


def project():
    return tomllib.loads(read(ROOT / "pyproject.toml").decode())["project"]


def validate_host(host, expected):
    actual = (host["os"], host["arch"].lower())
    require(actual == PLATFORMS[expected], f"host is not {expected}")
    require(
        host["implementation"] == "CPython"
        and host["bits"] == 64
        and re.fullmatch(r"3\.13\.\d+", host["python"]),
        "requires 64-bit CPython 3.13",
    )
    # Use the lock's universal requirements and evaluate markers for the
    # measured platform, including on the separate Linux comparison runner.
    args = [
        "uv",
        "export",
        "--offline",
        "--frozen",
        "--no-emit-project",
        "--extra",
        "dev",
        "--no-header",
        "--no-hashes",
        "--no-annotate",
    ]
    win = expected == "windows-x64"
    if win:
        args += ["--extra", "native"]
    marker_env = dict(
        platform_system=host["os"],
        platform_machine=host["arch"],
        sys_platform="win32" if win else host["os"].lower(),
        os_name="nt" if win else "posix",
        python_full_version=host["python"],
        python_version="3.13",
        implementation_name="cpython",
        platform_python_implementation="CPython",
    )
    deps = subprocess.check_output(args, cwd=ROOT).decode().splitlines()
    require(deps, "empty dependency lock")
    for dep in map(Requirement, deps):
        if dep.marker is None or dep.marker.evaluate(marker_env):
            name = normalize(dep.name)
            version = host["packages"].get(name)
            require(version and version in dep.specifier, f"missing or unlocked package {name}")
    require(host["packages"]["opencad-mcp"] == project()["version"], "wrong project version")


def host_info():
    require(os.environ.get("OPENCAD_TEST_SOLIDWORKS") != "1", "use a headless test session")
    packages = {normalize(p["name"]) for p in tomllib.loads(read(ROOT / "uv.lock").decode())["package"]}
    return dict(
        os=platform.system(),
        arch=platform.machine(),
        bits=8 * struct.calcsize("P"),
        implementation=platform.python_implementation(),
        python=platform.python_version(),
        packages={
            normalize(d.name): d.version
            for d in importlib.metadata.distributions()
            if normalize(d.name) in packages
        },
    )


def start(run):
    host = host_info()
    expected = next((k for k, v in PLATFORMS.items() if v == (host["os"], host["arch"].lower())), None)
    require(expected, "unsupported host")
    validate_host(host, expected)
    meta = dict(schema=1, platform=expected, host=host, source=source(), started_ns=time.time_ns())
    run.mkdir(mode=0o700, parents=True, exist_ok=False)
    (run / "start.json").write_bytes(encode(meta))
    print(expected, meta["source"])


def suite():
    """Obtain the complete test inventory without executing any tests or writing JUnit."""
    import pytest

    entries = {}

    class Inventory:
        def pytest_collection_finish(self, session):
            for item in session.items:
                base, sep, params = item.nodeid.partition("[")
                file, *names = base.split("::")
                key = ".".join([file.removesuffix(".py").replace("/", "."), *names]) + sep + params
                reasons = {m.kwargs["reason"] for m in item.iter_markers("skipif")}
                require(key not in entries, "duplicate test name")
                entries[key] = reasons

    options = os.environ.pop("PYTEST_ADDOPTS", None)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            code = pytest.main(["--collect-only", "-q", str(ROOT / "tests")], plugins=[Inventory()])
    finally:
        if options is not None:
            os.environ["PYTEST_ADDOPTS"] = options
    require(code == 0 and entries, "pytest collection failed")
    return entries


def junit(raw, tests):
    root = ET.fromstring(raw)
    require(root.tag == "testsuites" and len(root) == 1, "expected one pytest suite")
    group = root[0]
    rows = group.findall("testcase")
    require(
        group.tag == "testsuite"
        and len(rows) == int(group.attrib["tests"])
        and group.get("errors") == group.get("failures") == "0"
        and not group.findall(".//failure")
        and not group.findall(".//error"),
        "failed pytest suite",
    )
    seen, skipped = set(), {}
    for row in rows:
        key = row.attrib["classname"] + "." + row.attrib["name"]
        require(key not in seen and key in tests, "duplicate or unexpected JUnit test")
        seen.add(key)
        if (skip := row.find("skipped")) is not None:
            require(skip.get("type") == "pytest.skip", "unexpected xfail")
            skipped[key] = skip.attrib["message"]
    require(seen == tests.keys(), "incomplete JUnit test inventory")
    require(len(skipped) == int(group.attrib["skipped"]), "inconsistent skipped count")
    # Never include the raw hostname, logs, skipped text with paths or test properties.
    return dict(
        tests=len(rows),
        passed=len(rows) - len(skipped),
        skipped=skipped,
        seconds=float(group.attrib["time"]),
        xml_sha256=digest(raw),
        inventory_sha256=digest(encode(sorted(seen))),
    )


def validate_tests(result, tests, expected):
    skipped = result["skipped"]
    require(
        result["tests"] == len(tests)
        and result["passed"] == len(tests) - len(skipped) > 0
        and result["inventory_sha256"] == digest(encode(sorted(tests)))
        and re.fullmatch("[0-9a-f]{64}", result["xml_sha256"])
        and 0 < result["seconds"] < math.inf,
        "incomplete test results",
    )
    for key, reason in skipped.items():
        require(reason and reason in tests.get(key, ()), "unrecognized skip or reason")
    for key in tests:
        if ".test_live_" in key or ("test_viewer_webkit." in key and expected != "macos-arm64"):
            require(key in skipped, "desktop evidence outside headless scope")
        if key.endswith(".test_isolated_process_no_windows"):
            require((key in skipped) == (expected == "windows-x64"), "wrong Windows skip")


def linkage(raw, folder=None, since=0):
    calls = json.loads(raw)
    require(tuple(c["tool"] for c in calls) == TOOLS, "incomplete MCP sequence")
    results = {c["tool"]: c["result"] for c in calls}
    diagnosis = results["diagnose_model_failure"]
    require(
        diagnosis["valid"] is False and diagnosis["report"]["checks"][1]["passed"] is False,
        "undetected fault",
    )
    fixed = results["repair_model"]["plan"]
    example = json.loads(read(ROOT / "examples/four_bar.json"))
    span = fixed["parameters"]["span"]
    require(abs(span - 50) < 1e-6, "incorrect repaired span")
    example["parameters"]["span"] = span
    example["checks"][1]["target"] = 58.0
    example["assumptions"].append(
        f"Proposed span change from 48.5 to {span:.12g} using check 1. Review dependent dimensions."
    )
    initial = results["execute_modeling_plan"]
    changed = results["rebuild"]
    require(
        fixed == Plan.model_validate(example).model_dump(mode="json") == initial["plan"]
        and results["validate_modeling_plan"]["valid"] is True,
        "failed linkage repair",
    )
    example["parameters"]["angle"] = 85
    require(
        changed["plan"] == Plan.model_validate(example).model_dump(mode="json")
        and initial["id"] == changed["parent"] == 1
        and changed["id"] == 2,
        "incorrect rebuild",
    )
    frames = results["sample_motion"]["frames"]
    require([f["value"] for f in frames] == [25, 45, 60, 85, 110], "missing pose")
    for frame in frames:
        theta = math.radians(frame["value"])
        center = (25 + 20 * math.cos(theta), 20 * math.sin(theta), 9.5)
        mate = frame["mate_solution"]
        require(
            mate["rank"] == 12
            and mate["dof"] == 0
            and frame["interference"] == []
            and math.dist(center, frame["centers"]["coupler"]) < 1e-5,
            "invalid linkage pose",
        )
    checks = results["verify_dimensions"]["checks"]
    require(
        results["inspect_geometry"]["mate_solution"]["rank"] == 12
        and [r["target"] for r in checks] == [11, 58]
        and all(r["passed"] is True and abs(r["measured"] - r["target"]) <= 0.001 for r in checks)
        and results["check_assembly_interference"]["interference"] == []
        and results["compare_models"]["landmark_distance_mm"]["coupler"] > 1,
        "failed linkage",
    )
    require(calls[7]["images"] == 4, "missing rendered MCP views")
    for tool in ("render_multiview", "export_manufacturing_package"):
        data = results[tool]
        manifest = data["manifest"]
        files = manifest["sha256"]
        views = {"front", "side", "top", "iso"}
        require(
            views == manifest["views"].keys()
            and all(manifest["views"][v]["mm_per_pixel"] > 0 and v + ".png" in files for v in views)
            and re.fullmatch("[0-9a-f]{32}", data["directory"]),
            "missing MCP views",
        )
        if tool == "export_manufacturing_package":
            require(WHEEL_FILES | {"viewer.html"} <= files.keys(), "incomplete MCP exports")
        for name, checksum in files.items():
            require(
                re.fullmatch(r"[a-z_]+\.[a-z]+", name) and re.fullmatch("[0-9a-f]{64}", checksum),
                "invalid MCP manifest",
            )
            if folder is not None:
                path = folder / data["directory"]
                require(
                    not path.is_symlink() and digest(read(path / name, since)) == checksum,
                    "MCP export digest mismatch",
                )
    return dict(calls=len(calls), poses=len(frames), sha256=digest(raw))


def probe_wheel(since):
    """Install only hashed runtime dependencies and the release wheel outside the checkout."""
    dist = ROOT / "dist"
    name = f"opencad_mcp-{project()['version']}-py3-none-any.whl"
    wheel = dist / name
    checksum = digest(read(wheel, since))
    require(
        f"{checksum}  {name}" in read(dist / "SHA256SUMS", since).decode().splitlines(),
        "release wheel digest mismatch",
    )
    with ZipFile(wheel) as z:
        for path in (ROOT / "src/opencad").rglob("*.py"):
            require(z.read(path.relative_to(ROOT / "src").as_posix()) == read(path), "stale wheel code")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("OPENCAD_", "PYTHON", "VIRTUAL_ENV"))
        }
        home = base / "store"
        env.update(PYTHONNOUSERSITE="1", PYTHONUTF8="1", OPENCAD_HOME=str(home))
        windows = os.name == "nt"
        scripts = base / "env" / ("Scripts" if windows else "bin")
        python = scripts / ("python.exe" if windows else "python")
        cli = scripts / ("opencad.exe" if windows else "opencad")

        def run(*args, cwd=base):
            return subprocess.check_output(args, cwd=cwd, env=env, timeout=300)

        req = base / "runtime.txt"
        run(
            "uv",
            "export",
            "--offline",
            "--frozen",
            "--no-emit-project",
            "--no-dev",
            "--output-file",
            req,
            "--quiet",
            cwd=ROOT,
        )
        run("uv", "venv", "--offline", "--python", sys.executable, base / "env")
        run("uv", "pip", "install", "--offline", "--python", python, "--require-hashes", "-r", req)
        run("uv", "pip", "install", "--offline", "--python", python, "--no-deps", wheel)
        run("uv", "pip", "check", "--offline", "--python", python)
        version = (
            run(
                python,
                "-I",
                "-c",
                """
import opencad, sys
from importlib.metadata import version
from pathlib import Path
if not Path(opencad.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()):
    raise RuntimeError("imported from outside wheel environment")
print(version("opencad-mcp"))
""",
            )
            .decode()
            .strip()
        )
        doctor = json.loads(run(cli, "doctor"))
        build = json.loads(
            run(cli, "build", ROOT / "examples/four_bar.json", "--formats", "step", "brep", "inspection")
        )
        out = Path(build["directory"]).resolve()
        require(out.parent == home, "unexpected wheel output")
        files = {key: read(out / key, since) for key in WHEEL_FILES}
        require(digest(read(wheel)) == checksum, "wheel changed during test")
        return dict(
            name=name, sha256=checksum, version=version, doctor=doctor, files=build["manifest"]["sha256"]
        ), files


def verify_linkage_sheet(raw, checks):
    """Check the installed CLI's CSV against the known assembly and exact report."""
    rows = list(csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline="")))
    require(len(rows) == len(checks) == 2, "incomplete wheel inspection")
    for index, (row, check) in enumerate(zip(rows, checks, strict=True)):
        target = (11, 58)[index]
        measured = float(row["measured"])
        require(
            row["check_index"] == str(index)
            and row["metric"] == check["metric"] == ("z", "x")[index]
            and row["component"] == (check["component"] or "") == ("", "coupler")[index]
            and row["unit"] == "mm"
            and float(row["target"]) == check["target"] == target
            and float(row["tolerance"]) == check["tolerance"] == 0.001
            and measured == check["measured"]
            and abs(measured - target) <= 0.001
            and row["status"] == "PASS",
            "wrong wheel inspection measurement",
        )


def verify_wheel(wheel, files, host):
    doc = wheel["doctor"]
    require(
        wheel["version"] == host["packages"]["opencad-mcp"]
        and wheel["name"] == f"opencad_mcp-{wheel['version']}-py3-none-any.whl"
        and re.fullmatch("[0-9a-f]{64}", wheel["sha256"]),
        "wheel identity mismatch",
    )
    require(
        (doc["platform"], doc["arch"], doc["python"]) == (host["os"], host["arch"], host["python"])
        and doc["cadquery"] == host["packages"]["cadquery"]
        and doc["ocp"] == host["packages"]["cadquery-ocp"]
        and doc["mcp"] == host["packages"]["mcp"]
        and doc["bridge_configured"] is False
        and abs(doc["test_cube_mm3"] - 125) < 1e-7,
        "wheel doctor mismatch",
    )
    require(files.keys() == WHEEL_FILES and hashes(files) == wheel["files"], "wheel export mismatch")
    plan = Plan.model_validate_json(read(ROOT / "examples/four_bar.json"))
    report = json.loads(files["report.json"])
    total = report["total"]
    require(
        json.loads(files["plan.json"]) == plan.model_dump(mode="json")
        and report["parameters"] == plan.parameters
        and report["mate_solution"]["rank"] == 12
        and total["valid"] is True
        and total["solids"] == 4
        and abs(total["volume"] - (2 * (58 + 28) * 8 - 8 * math.pi * 4) * 3) < 1e-5
        and [r["target"] for r in report["checks"]] == [11, 58]
        and all(r["passed"] is True for r in report["checks"]),
        "wheel model failed",
    )
    verify_linkage_sheet(files["inspection.csv"], report["checks"])
    return dict(version=wheel["version"], sha256=wheel["sha256"], doctor=doc, volume_mm3=total["volume"])


def cases():
    items = sorted((ROOT / "bench/cases").glob("L*.json"))
    require(len(items) == 15, "expected 15 frozen CAD-Bench cases")
    return items


def benchmark(case, data):
    result = validate_bundle(case, data)
    info = {}
    for stage, filename in (("base", "report.json"), ("variant", "variant.json")):
        total = json.loads(data[filename])["total"]
        coordinates = [*total["center"], *total["bounds"][0], *total["bounds"][1]]
        require(
            len(coordinates) == 9 and all(math.isfinite(x) for x in coordinates), "invalid placement"
        )
        info[stage] = dict(
            solids=total["solids"],
            volume_mm3=total["volume"],
            placement=coordinates,
            checks=[r["name"] for r in result["independent"][stage]],
        )
    require(0 < result["seconds"]["total"] < math.inf, "invalid benchmark time")
    return dict(
        **info,
        exchange=result["exchange"],
        seconds=result["seconds"]["total"],
        evidence_sha256=digest(data["evidence.json"]),
        run_sha256=digest(data["run.sha256.json"]),
    )


def collect(run, expected):
    meta = json.loads(read(run / "start.json"))
    host = host_info()
    validate_host(host, expected)
    require(
        meta["platform"] == expected and meta["host"] == host and meta["source"] == source(),
        "source or host changed since start",
    )
    since = meta["started_ns"]
    package = run / (expected + ".zip")
    require(not package.exists(), "qualification already exists")
    tests = suite()
    pytest = junit(read(run / "pytest.xml", since), tests)
    validate_tests(pytest, tests, expected)
    folder = run / "linkage"
    raw = read(folder / "roundtrip.json", since)
    linkage(raw, folder, since)
    files = {"pytest.json": encode(pytest), "roundtrip.json": raw}
    bench = run / "bench"
    require(
        not folder.is_symlink()
        and not bench.is_symlink()
        and {p.name for p in bench.iterdir()} == {c.stem for c in cases()},
        "unexpected case set",
    )
    for case in cases():
        sub = bench / case.stem
        require(
            not sub.is_symlink() and {p.name for p in sub.iterdir()} == set(ARCHIVE_FILES),
            f"incomplete case {case.stem}",
        )
        data = {name: read(sub / name, since) for name in ARCHIVE_FILES}
        benchmark(case, data)
        files.update({f"bench/{case.stem}/{name}": buf for name, buf in data.items()})
    wheel, outputs = probe_wheel(since)
    verify_wheel(wheel, outputs, host)
    files["wheel.json"] = encode(wheel)
    files.update({"wheel/" + key: value for key, value in outputs.items()})
    require(
        meta["source"] == source() and host_info() == host, "source or host changed during collection"
    )
    files["environment.json"] = encode(dict(**meta, completed_ns=time.time_ns()))
    # Only specific generated files above, never the runner's JUnit XML, database,
    # project tree, desktop captures, wheel store or entire artifact directory.
    for name, data in files.items():
        if not name.endswith(".png"):
            require(
                not re.search(rb"/(?:Users|home)/|[A-Za-z]:[\\/]|BEGIN [A-Z ]*PRIVATE KEY", data),
                f"unexpected machine data in {name}",
            )
    with tempfile.TemporaryDirectory(dir=run) as tmp:
        stage = Path(tmp) / package.name
        with ZipFile(stage, "x", compression=ZIP_DEFLATED) as z:
            for name, data in sorted(files.items()):
                z.writestr(name, data)
            z.writestr("sha256.json", encode(hashes(files)))
        result = verify(stage, expected, meta["source"], tests)
        stage.rename(package)
    print(encode(result | {"cases": len(result["cases"])}).decode())


def verify(path, expected, source_info, tests):
    names = {"environment.json", "pytest.json", "roundtrip.json", "wheel.json"}
    names.update("wheel/" + name for name in WHEEL_FILES)
    names.update(f"bench/{case.stem}/{name}" for case in cases() for name in ARCHIVE_FILES)
    require(
        path.is_file() and not path.is_symlink() and path.name == expected + ".zip", "unexpected archive"
    )
    with ZipFile(path) as z:
        require(
            sorted(z.namelist()) == sorted(names | {"sha256.json"})
            and sum(i.file_size for i in z.infolist()) < 128 * 1024**2,
            "invalid archive inventory",
        )
        files = {name: z.read(name) for name in names}
        require(hashes(files) == json.loads(z.read("sha256.json")), "qualification hash mismatch")
    meta = json.loads(files["environment.json"])
    require(
        meta["schema"] == 1
        and meta["platform"] == expected
        and meta["source"] == source_info
        and 0 < meta["started_ns"] < meta["completed_ns"],
        "wrong platform, source or run metadata",
    )
    host = meta["host"]
    validate_host(host, expected)
    pytest = json.loads(files["pytest.json"])
    validate_tests(pytest, tests, expected)
    mcp = linkage(files["roundtrip.json"])
    wheel = verify_wheel(
        json.loads(files["wheel.json"]), {k: files["wheel/" + k] for k in WHEEL_FILES}, host
    )
    rows = {}
    for case in cases():
        rows[case.stem] = benchmark(case, {n: files[f"bench/{case.stem}/{n}"] for n in ARCHIVE_FILES})
    return dict(
        archive_sha256=digest(read(path)),
        python=host["python"],
        pytest=pytest,
        wheel=wheel,
        mcp=mcp,
        cases=rows,
    )


def compare(results):
    require(results.keys() == PLATFORMS.keys(), "expected macOS ARM64, Windows x64 and Linux x64")
    rows = list(results.values())

    def distinct(values):
        require(len(set(values)) == len(rows), "reused evidence across platforms")

    distinct(r["pytest"]["xml_sha256"] for r in rows)
    distinct(r["mcp"]["sha256"] for r in rows)
    comparison = {}
    for case in cases():
        spec = json.loads(read(case))
        values = [r["cases"][case.stem] for r in rows]
        distinct(v["evidence_sha256"] for v in values)
        comparison[case.stem] = {}
        for stage in ("base", "variant"):
            entries = [v[stage] for v in values]
            require(
                len({e["solids"] for e in entries}) == len({tuple(e["checks"]) for e in entries}) == 1,
                f"{case.stem} {stage} solid count or checks differ",
            )
            volumes = [e["volume_mm3"] for e in entries]
            delta = (max(volumes) - min(volumes)) / min(volumes)
            placement = max(
                max(col) - min(col) for col in zip(*(e["placement"] for e in entries), strict=True)
            )
            require(
                delta <= spec["max_exchange_volume_error"]
                and placement <= spec["plan"]["checks"][0]["tolerance"],
                f"{case.stem} {stage} mismatch",
            )
            comparison[case.stem][stage] = dict(
                relative_volume_spread=delta, max_coordinate_spread_mm=placement
            )
    return comparison


def acceptance_markdown(summary):
    """Present only validated measurements and counts. Omit filenames from runner logs."""
    lines = [
        "## OpenCAD-MCP headless acceptance",
        "",
        f"Commit `{summary['source']['commit']}`",
        "",
        "| Platform | Python | Passed | Skipped | MCP calls | Poses | Cases | CAD-Bench seconds |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name in PLATFORMS:
        host = summary["platforms"][name]
        tests, mcp, cases = host["pytest"], host["mcp"], host["cases"]
        elapsed = sum(row["seconds"] for row in cases.values())
        lines.append(
            f"| {name} | {host['python']} | {tests['passed']} | {len(tests['skipped'])} "
            f"| {mcp['calls']} | {mcp['poses']} | {len(cases)} | {elapsed:.2f} |"
        )
    lines.extend(
        [
            "",
            "The installed wheels reproduced the four-bar assembly and its dimensional inspection sheet. "
            "The comparison artifact lists individual skips. Live SOLIDWORKS acceptance remains separate.",
            "",
            "### Cross-platform spread",
            "",
            "Each entry shows the larger spread across the original and edited models. "
            "Coordinate spread covers the centroid and bounding box in millimetres.",
            "",
            "| CAD-Bench case | Relative volume spread | Coordinate spread (mm) |",
            "|---|---:|---:|",
        ]
    )
    for name, stages in summary["comparisons"].items():
        volume = max(row["relative_volume_spread"] for row in stages.values())
        location = max(row["max_coordinate_spread_mm"] for row in stages.values())
        lines.append(f"| `{name}` | {volume:.6g} | {location:.6g} |")
    return "\n".join(lines) + "\n"


def aggregate(folder, output, markdown=None):
    require(
        {p.name for p in folder.iterdir()} == {p + ".zip" for p in PLATFORMS},
        "expected exactly three platform archives",
    )
    revision, tests = source(), suite()
    require(not revision["dirty"], "comparison requires a clean checkout")
    results = {k: verify(folder / (k + ".zip"), k, revision, tests) for k in PLATFORMS}
    summary = dict(source=revision, platforms=results, comparisons=compare(results))
    with output.open("xb") as f:
        f.write(encode(summary))
    if markdown is not None:
        with markdown.open("x", encoding="utf-8", newline="\n") as f:
            f.write(acceptance_markdown(summary))
    print("All three headless runs verified against", revision["sha256"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for cmd in ("start", "collect"):
        p = sub.add_parser(cmd)
        p.add_argument("--run", type=Path, required=True)
        if cmd == "collect":
            p.add_argument("--platform", choices=PLATFORMS, required=True)
    p = sub.add_parser("aggregate")
    p.add_argument("--input", type=Path, required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--markdown", type=Path)
    args = parser.parse_args()
    if args.command == "start":
        start(args.run)
    elif args.command == "collect":
        collect(args.run, args.platform)
    else:
        aggregate(args.input, args.output, args.markdown)


if __name__ == "__main__":
    main()
