"""Negative controls for evidence parsing. All synthetic records stay inside these tests."""

import copy
import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def qa():
    with pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(ROOT / "scripts"))
        import qualify

        yield qualify


INVENTORY = {"tests.sample.test_open": set(), "tests.sample.test_optional": {"Optional fixture"}}
XML = b"""<testsuites><testsuite hostname="private-host" tests="2" time="1.35"
    skipped="1" errors="0" failures="0">
    <testcase classname="tests.sample" name="test_open"><system-out>private-log</system-out></testcase>
    <testcase classname="tests.sample" name="test_optional">
    <skipped type="pytest.skip" message="Optional fixture">/private/path/test.py:3</skipped></testcase>
    </testsuite></testsuites>"""


def test_junit_uses_skip_message_and_suppresses_paths(qa):
    result = qa.junit(XML, INVENTORY)
    qa.validate_tests(result, INVENTORY, "linux-x64")
    assert result["passed"] == 1 and result["tests"] == 2
    assert result["skipped"] == {"tests.sample.test_optional": "Optional fixture"}
    assert result["xml_sha256"] == qa.digest(XML)
    assert "private" not in json.dumps(result)


@pytest.mark.parametrize(
    "before,after",
    [
        (b'errors="0"', b'errors="1"'),
        (b'tests="2"', b'tests="1"'),
        (b'skipped="1"', b'skipped="0"'),
        (b"test_open", b"test_optional"),
        (b"system-out", b"failure"),
        (b"pytest.skip", b"pytest.xfail"),
        (b"Optional fixture", b"unexpected reason"),
    ],
)
def test_failed_incomplete_or_wrong_skip_rejected(qa, before, after):
    with pytest.raises(ValueError):
        result = qa.junit(XML.replace(before, after), INVENTORY)
        qa.validate_tests(result, INVENTORY, "linux-x64")


def test_filtered_run_and_wrong_platform_skip(qa):
    with pytest.raises(ValueError, match="inventory"):
        qa.junit(XML, {**INVENTORY, "tests.sample.test_missing": set()})
    key = b"test_isolated_process_no_windows"
    inventory = {"tests.sample.test_open": set(), "tests.sample." + key.decode(): {"Optional fixture"}}
    result = qa.junit(XML.replace(b"test_optional", key), inventory)
    with pytest.raises(ValueError, match="Windows skip"):
        qa.validate_tests(result, inventory, "macos-arm64")


def test_platform_is_a_constraint_not_an_override(qa, tmp_path, monkeypatch):
    monkeypatch.delenv("OPENCAD_TEST_SOLIDWORKS", raising=False)
    host = qa.host_info()
    wrong = next(k for k, v in qa.PLATFORMS.items() if host["os"] != v[0])
    with pytest.raises(ValueError, match="host"):
        qa.validate_host(host, wrong)
    with pytest.raises(ValueError, match="three platform"):
        qa.aggregate(tmp_path, tmp_path / "out.json")
    assert not (tmp_path / "out.json").exists()
    sample = tmp_path / "sample"
    sample.write_text("test", encoding="ascii")
    os.utime(sample, ns=(1000000000, 1000000000))
    with pytest.raises(ValueError, match="stale"):
        qa.read(sample, 2000000000)


def test_source_contains_real_checkout_bytes(qa, tmp_path, monkeypatch):
    class FakeGit:
        @staticmethod
        def check_output(args, cwd):
            return {"ls-files": b"uv.lock\0", "status": b" M uv.lock", "rev-parse": b"fixture\n"}[
                args[1]
            ]

    monkeypatch.setattr(qa, "ROOT", tmp_path)
    monkeypatch.setattr(qa, "subprocess", FakeGit)
    f = tmp_path / "uv.lock"
    f.write_bytes(b"test\r\n")
    record = qa.source()
    assert record["dirty"] and record["commit"] == "fixture"
    f.write_bytes(b"test\n")
    assert qa.source() == record
    f.write_bytes(b"changed\n")
    assert qa.source()["sha256"] != record["sha256"]


def test_archive_refuses_wrong_contents_or_source_before_loading_data(qa, tmp_path, monkeypatch):
    monkeypatch.setattr(qa, "cases", lambda: [])
    path = tmp_path / "linux-x64.zip"
    data = {"wheel/" + k: b"fixture" for k in qa.WHEEL_FILES}
    data.update({"pytest.json": b"{}", "roundtrip.json": b"[]", "wheel.json": b"{}"})
    data["environment.json"] = qa.encode(dict(schema=1, platform="linux-x64", source="old"))
    for field, reason in [
        ("unexpected", "inventory"),
        ("tampered", "hash mismatch"),
        ("original", "source"),
    ]:
        with ZipFile(path, "w") as z:
            for name, raw in data.items():
                z.writestr(name, b"changed" if field == "tampered" else raw)
            if field == "unexpected":
                z.writestr("../private", b"ignored")
            z.writestr("sha256.json", qa.encode(qa.hashes(data)))
        with pytest.raises(ValueError, match=reason):
            qa.verify(path, "linux-x64", "current", {})


def test_missing_calls_rejected(qa):
    with pytest.raises(ValueError, match="MCP sequence"):
        qa.linkage(b"[]")


def test_linkage_sheet_rejects_missing_or_misattributed_checks(qa):
    sheet = (
        b"check_index,metric,component,unit,target,measured,tolerance,status\r\n"
        b"0,z,,mm,11,11,0.001,PASS\r\n"
        b"1,x,coupler,mm,58,58,0.001,PASS\r\n"
    )
    checks = [
        dict(metric="z", component=None, target=11, measured=11, tolerance=0.001),
        dict(metric="x", component="coupler", target=58, measured=58, tolerance=0.001),
    ]
    qa.verify_linkage_sheet(sheet, checks)
    for old, new in [(b"coupler", b"other"), (b"mm", b"in"), (b"58,58", b"58,59"), (b"PASS", b"FAIL")]:
        with pytest.raises(ValueError, match="measurement"):
            qa.verify_linkage_sheet(sheet.replace(old, new), checks)
    with pytest.raises(ValueError, match="incomplete"):
        qa.verify_linkage_sheet(sheet.split(b"1,x")[0], checks)


def test_acceptance_summary_keeps_worst_spread_and_omits_raw_skips(qa):
    host = dict(
        python="3.13.1",
        pytest=dict(passed=3, skipped={"desktop": "private message"}),
        mcp=dict(calls=14, poses=5),
        cases={"flange": {"seconds": 1.25}},
    )
    stages = dict(
        base=dict(relative_volume_spread=0.0003, max_coordinate_spread_mm=0.001),
        variant=dict(relative_volume_spread=0.0002, max_coordinate_spread_mm=0.002),
    )
    report = qa.acceptance_markdown(
        dict(
            source={"commit": "abc"},
            platforms=dict.fromkeys(qa.PLATFORMS, host),
            comparisons={"flange": stages},
        )
    )
    for key in qa.PLATFORMS:
        assert f"| {key} | 3.13.1 | 3 | 1 | 14 | 5 | 1 | 1.25 |" in report
    assert "0.0003 | 0.002" in report and "private message" not in report


def test_comparison_refuses_replays_and_geometry_changes(qa, monkeypatch):
    one = ROOT / "bench/cases/L1_flange.json"
    monkeypatch.setattr(qa, "cases", lambda: [one])
    sample = dict(solids=1, volume_mm3=120, placement=[0] * 9, checks=["bore"])
    fixtures = {
        key: dict(
            pytest=dict(xml_sha256=i),
            mcp=dict(sha256=i),
            cases={one.stem: dict(evidence_sha256=i, base=sample, variant=copy.deepcopy(sample))},
        )
        for i, key in enumerate(qa.PLATFORMS)
    }
    assert qa.compare(fixtures)[one.stem]["base"]["max_coordinate_spread_mm"] == 0
    with pytest.raises(ValueError, match="reused"):
        qa.compare(fixtures | {"windows-x64": fixtures["linux-x64"]})
    bad = fixtures["windows-x64"]["cases"][one.stem]
    bad["variant"]["placement"][0] = 1
    with pytest.raises(ValueError, match="variant mismatch"):
        qa.compare(fixtures)
    bad["variant"] = sample
    bad["base"] = dict(sample, volume_mm3=121)
    with pytest.raises(ValueError, match="base mismatch"):
        qa.compare(fixtures)
