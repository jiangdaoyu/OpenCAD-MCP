"""Negative controls for CAD-Bench publication and external STEP evidence."""

import json
import shutil
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def sample(tmp_path_factory):
    # Produce an actual package without relying on mutable checked-in archives.
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT / "scripts"))
        import archive_bench
        import bench
        import freecad_readback

        run = tmp_path_factory.mktemp("bench-run")
        case = ROOT / "bench" / "cases" / "L1_flange.json"
        assert bench.run_case(case, run) == 0
        folder = run / case.stem
        data = {name: (folder / name).read_bytes() for name in archive_bench.ARCHIVE_FILES}
        yield archive_bench, freecad_readback, run, case, data


def _checksums(payload, files):
    return {name: sha256(payload[name]).hexdigest() for name in files}


def _corrupt(payload, filename, field, value):
    obj = json.loads(payload[filename])
    target = obj
    for key in field[:-1]:
        target = target[key]
    target[field[-1]] = value
    payload[filename] = json.dumps(obj).encode()


@pytest.mark.parametrize(
    ("file", "field", "value"),
    [
        ("case.json", ("change", "width"), 15),
        ("case.json", ("max_exchange_volume_error",), 0.1),
        ("variant-plan.json", ("parameters", "width"), 10),
        ("variant.json", ("parameters", "width"), 10),
        ("evidence.json", ("independent", "base", 0, "passed"), False),
        ("evidence.json", ("independent", "variant"), []),
        ("evidence.json", ("independent", "variant", 0, "measured"), 999),
        ("evidence.json", ("displacement", "removed"), ["unit.body"]),
        ("evidence.json", ("collisions", "threshold_mm3"), 1.0),
        ("evidence.json", ("variant_interference",), [{"volume_mm3": 10}]),
        ("evidence.json", ("exchange", "step", "volume_relative_error"), 0.1),
        ("evidence.json", ("exchange", "brep", "center_error_mm"), 1.0),
        ("evidence.json", ("exchange", "step", "bounds_error_mm"), 1.0),
        ("manifest.json", ("sha256",), {}),
    ],
)
def test_inconsistent_run_rejected_even_with_matching_run_hashes(sample, file, field, value):
    arch, _, _, case, original = sample
    payload = original.copy()
    _corrupt(payload, file, field, value)
    payload["run.sha256.json"] = json.dumps(_checksums(payload, arch.FILES)).encode()
    with pytest.raises(ValueError):
        arch.validate_bundle(case, payload)


def test_unbound_file_and_missing_completion_marker(sample):
    arch, _, _, case, payload = sample
    assert arch.validate_bundle(case, payload)["passed"]
    for name in arch.FILES:
        with pytest.raises(ValueError, match="run checksum"):
            arch.validate_bundle(case, payload | {name: payload[name] + b" "})
    incomplete = payload.copy()
    del incomplete["run.sha256.json"]
    with pytest.raises(ValueError, match="incomplete"):
        arch.validate_bundle(case, incomplete)


def _copy_case(root, source):
    (root / "cases").mkdir(exist_ok=True)
    shutil.copyfile(source, root / "cases" / source.name)


def test_failed_late_case_preserves_published_files(sample, tmp_path):
    arch, _, run, case, _ = sample
    _copy_case(tmp_path, case)
    _copy_case(tmp_path, ROOT / "bench" / "cases" / "L5_engine.json")
    dest = tmp_path / "reference"
    dest.mkdir()
    old = dest / (case.stem + ".zip")
    old.write_bytes(b"original")
    with pytest.raises(ValueError, match="missing run"):
        arch.archive(run, tmp_path)
    assert old.read_bytes() == b"original"
    assert not (dest / "SHA256SUMS").exists()


def test_archive_roundtrip_and_shifted_readback(sample, tmp_path):
    arch, reader, run, case, payload = sample
    _copy_case(tmp_path, case)
    assert len(arch.archive(run, tmp_path)) == 1
    archive = tmp_path / "reference" / (case.stem + ".zip")
    with ZipFile(archive) as bundle:
        assert sorted(bundle.namelist()) == sorted(arch.ARCHIVE_FILES)
        assert {k: bundle.read(k) for k in arch.ARCHIVE_FILES} == payload
    targets = reader._prepare(tmp_path, tmp_path)
    assert (tmp_path / (case.stem + ".step")).read_bytes() == payload["model.step"]
    reference, spec, digest = targets[case.stem]
    assert spec == json.loads(case.read_bytes())
    assert digest == sha256(archive.read_bytes()).hexdigest()

    # Synthetic readback records isolate the decision rule from the FreeCAD executable.
    row = {
        "valid": True,
        "solids": reference["solids"],
        "volume_mm3": reference["volume"],
        "bounds_mm": reference["bounds"],
        "center_mm": reference["center"],
    }
    result = {"shapes": {case.stem: row}}
    verified = reader._compare(deepcopy(result), targets)
    assert verified["passed"] and verified["shapes"][case.stem]["source_sha256"] == digest
    for key in ("bounds_mm", "center_mm"):
        shifted = deepcopy(result)
        vector = shifted["shapes"][case.stem][key]
        if key == "bounds_mm":
            vector = vector[1]
        vector[0] += 1.0
        assert not reader._compare(shifted, targets)["passed"]
    with pytest.raises(ValueError, match="case set"):
        reader._compare({"shapes": {}}, targets)
    archive.write_bytes(archive.read_bytes() + b"changed")
    with pytest.raises(ValueError, match="bundle changed"):
        reader._prepare(tmp_path, tmp_path)
