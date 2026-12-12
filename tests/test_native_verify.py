"""Offline simulation of the bridge acceptance client. No Windows endpoint is contacted."""

import base64
import hashlib
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from opencad.native import capabilities
from opencad.native.protocol import CHUNK

SPEC = importlib.util.spec_from_file_location(
    "verify_bridge", Path(__file__).resolve().parents[1] / "scripts" / "verify_bridge.py"
)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)


class Simulation:
    """Use independent OCCT geometry to exercise STEP parsing, with synthetic wire data."""

    def __init__(self, folder, fault=None):
        self.folder = folder
        self.fault = fault
        self.calls = []
        self.jobs = {}
        self.session = "f" * 32
        self.cancelled = False
        self.dropped = False
        self.secret = "test-credential-never-print"

    def __call__(self, action, data):
        self.calls.append(action)
        if action == "capabilities":
            return capabilities()
        if action == "open":
            return {"session": self.session}
        assert data["session"] == self.session
        if action == "close":
            return {"closed": True}
        if action == "submit":
            key = data["request_id"]
            length = data["plan"]["parameters"]["length"]
            self.jobs.setdefault(key, length)
            if self.fault == "lost_ack" and not self.dropped:
                self.dropped = True
                raise httpx.ReadTimeout(self.secret)
            return {"job": key}
        if action == "cancel":
            self.cancelled = True
            return {}
        key = data["job"]
        length = self.jobs[key]
        if self.cancelled:
            return {"job": key, "state": "cancelled"}
        if self.fault == "abort":
            raise RuntimeError(self.session + self.secret)
        import cadquery as cq

        stock = cq.Solid.makeBox(length, 30, 6)
        tool = cq.Solid.makeCylinder(4, 8, pnt=(length / 2, 15, -1))
        part = stock.cut(tool)
        path = self.folder / f"sim-{length}.step"
        if not path.exists():
            cq.exporters.export(part, str(path))
        files = {
            "part0.step": path.read_bytes(),
            "part0.SLDPRT": b"simulation" * 40000 + str(length).encode(),
        }
        if action == "status":
            manifest = {
                n: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()} for n, b in files.items()
            }
            if self.fault == "digest":
                manifest["part0.step"]["sha256"] = "0" * 64
            return {
                "job": key,
                "state": "done",
                "revision": "simulation",
                "warnings": [],
                "checks": [{"passed": True}],
                "files": manifest,
                "measurements": {
                    "part": {
                        "min": [0, 0, 0],
                        "max": [length, 30, 6.01 if self.fault == "span" else 6],
                        "volume": part.Volume(),
                    }
                },
            }
        assert action == "download"
        name = data["name"]
        buf = files[name]
        offset = data["offset"]
        block = buf[offset : offset + CHUNK]
        limit = offset + len(block)
        return {
            "name": name,
            "offset": offset,
            "bytes": len(buf),
            "base64": base64.b64encode(block).decode(),
            "next_offset": limit if limit < len(buf) else None,
            "chunk_sha256": hashlib.sha256(block).hexdigest(),
        }


@pytest.mark.parametrize(
    "missing", ["OPENCAD_TEST_BRIDGE", "OPENCAD_BRIDGE_URL", "OPENCAD_BRIDGE_TOKEN"]
)
def test_default_does_not_connect(monkeypatch, missing, tmp_path):
    for name in ("OPENCAD_TEST_BRIDGE", "OPENCAD_BRIDGE_URL", "OPENCAD_BRIDGE_TOKEN"):
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv(missing)
    monkeypatch.setattr("opencad.native.request", lambda *args: pytest.fail("network access"))
    assert verify.main() == 2
    with pytest.raises(verify.VerificationError, match="opt_in_missing"):
        verify.run(tmp_path / "unexpected")
    assert not (tmp_path / "unexpected").exists()


@pytest.mark.parametrize(
    ("fault", "expected"),
    [
        ("lost_ack", None),
        ("digest", "file_digest_mismatch"),
        ("span", "dimension_mismatch"),
        ("abort", "status_failed"),
    ],
)
def test_simulation_roundtrip(tmp_path, fault, expected):
    fake = Simulation(tmp_path, fault)
    report = verify.run(tmp_path / "result", simulation=fake)
    text = (tmp_path / "result" / "report.json").read_text()
    assert json.loads(text) == report
    assert report["mode"] == "simulation" and report["lease_closed"]
    assert report["passed"] == (expected is None)
    assert fake.session not in text and fake.secret not in text
    assert fake.calls[-1] == "close"
    if expected:
        assert report["failure"] == expected
        assert fake.cancelled == (fault == "abort")
    else:
        assert fake.calls.count("submit") == 3
        assert set(fake.jobs.values()) == {50, 60}
        assert fake.calls.count("download") == 6
        for case in report["cases"]:
            assert set(case["metrics"]) == {"x", "y", "z", "volume"}
            assert all(v["passed"] for v in case["metrics"].values())
            assert len(case["step"]["sha256"]) == len(case["sldprt"]["sha256"]) == 64
