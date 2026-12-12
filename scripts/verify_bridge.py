"""Explicitly authorized round trip through a dedicated SOLIDWORKS bridge lease."""

import base64
import hashlib
import json
import math
import os
import re
import secrets
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "examples" / "shared.json"
LENGTHS = (50, 60)
TOLERANCES = {"x": 0.005, "y": 0.005, "z": 0.005, "volume": 0.01}
TERMINAL = {"done", "cancelled", "failed", "timeout"}


class VerificationError(Exception):
    """Static reason codes only. Never copy messages from a remote service into evidence."""


def check(condition, code):
    if not condition:
        raise VerificationError(code)


def call(rpc, action, data):
    import httpx

    # Only repeat idempotent requests. A lost submit response reuses the exact same key.
    for attempt in range(3):
        try:
            return rpc(action, data)
        except httpx.TransportError:
            if action == "open" or attempt == 2:
                raise
            time.sleep(0.2 * (attempt + 1))


def poll(rpc, query, timeout):
    deadline = time.monotonic() + timeout
    while True:
        report = call(rpc, "status", query)
        check(report["job"] == query["job"], "job_mismatch")
        if report["state"] in TERMINAL:
            return report
        check(report["state"] in ("running", "queued", "cancelling"), "invalid_job_state")
        check(time.monotonic() < deadline, "poll_timeout")
        time.sleep(0.5)


def download(rpc, query, name, metadata, target=None):
    from opencad.native.protocol import CHUNK, MAX_FILE

    digest = hashlib.sha256()
    size = metadata["bytes"]
    check(type(size) is int and 0 < size <= MAX_FILE, "invalid_file_size")
    offset = 0
    while offset < size:
        reply = call(rpc, "download", {**query, "name": name, "offset": offset})
        block = base64.b64decode(reply["base64"], validate=True)
        check(
            reply["name"] == name
            and reply["offset"] == offset
            and reply["bytes"] == size
            and len(block) == min(CHUNK, size - offset),
            "invalid_chunk",
        )
        check(hashlib.sha256(block).hexdigest() == reply["chunk_sha256"], "chunk_digest_mismatch")
        digest.update(block)
        if target is not None:
            target.write(block)
        offset += len(block)
        check(reply["next_offset"] == (offset if offset < size else None), "invalid_next_offset")
    check(digest.hexdigest() == metadata["sha256"], "file_digest_mismatch")
    return {"bytes": offset, "sha256": digest.hexdigest()}


def compare(plan, report, path):
    import cadquery as cq
    from opencad.engine import build

    local = build(plan).report["total"]
    native = report["measurements"]["part"]
    check(all(len(native[k]) == 3 for k in ("min", "max")), "invalid_native_bounds")
    shapes = cq.importers.importStep(str(path)).vals()
    check(
        len(shapes) == 1 and shapes[0].isValid() and len(shapes[0].Solids()) == 1,
        "invalid_step_topology",
    )
    step = shapes[0]
    bounds = step.BoundingBox()
    native_values = {key: native["max"][i] - native["min"][i] for i, key in enumerate("xyz")}
    native_values["volume"] = native["volume"]
    imported = {"volume": step.Volume(), "x": bounds.xlen, "y": bounds.ylen, "z": bounds.zlen}
    result = {}
    for metric, tolerance in TOLERANCES.items():
        values = {
            "independent": local[metric],
            "native": native_values[metric],
            "step": imported[metric],
        }
        check(
            all(type(v) in (float, int) and math.isfinite(v) and v > 0 for v in values.values()),
            "invalid_measurement",
        )
        spread = max(values.values()) - min(values.values())
        result[metric] = {
            **values,
            "spread": spread,
            "tolerance": tolerance,
            "passed": spread <= tolerance,
        }
    return result


def run(output, *, simulation=None):
    """Only an explicitly injected offline transport can generate simulation evidence."""
    if simulation is None:
        check(
            os.getenv("OPENCAD_TEST_BRIDGE") == "1"
            and os.getenv("OPENCAD_BRIDGE_URL")
            and os.getenv("OPENCAD_BRIDGE_TOKEN"),
            "opt_in_missing",
        )
        from opencad.native import request as rpc
    else:
        rpc = simulation
    from opencad.ir import Plan

    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    template = SHARED.read_bytes()
    evidence = {
        "mode": "simulation" if simulation is not None else "live_bridge",
        "client_platform": sys.platform,
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "shared_sha256": hashlib.sha256(template).hexdigest(),
        "cases": [],
        "passed": False,
        "lease_closed": False,
    }
    session = None
    pending = None
    stage = "capabilities"
    try:
        info = call(rpc, "capabilities", {})
        check(
            info["engine"] == "solidworks-com"
            and info["protocol"] == 1
            and {"box", "cylinder", "translate", "cut"} <= set(info["operations"])
            and {"sldprt", "step"} <= set(info["formats"]),
            "incompatible_bridge",
        )
        stage = "open"
        session = call(rpc, "open", {})["session"]
        for length in LENGTHS:
            start = time.monotonic()
            stage = "prepare"
            plan = Plan.model_validate_json(template)
            plan.parameters["length"] = float(length)
            data = plan.model_dump(mode="json")
            digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
            case = {"length_mm": length, "plan_sha256": digest, "passed": False}
            evidence["cases"].append(case)
            stage = "submit"
            job = call(rpc, "submit", {"session": session, "request_id": digest, "plan": data})["job"]
            pending = {"session": session, "job": job}
            stage = "status"
            report = poll(rpc, pending, 240)
            query, pending = pending, None
            check(report["state"] == "done", "native_" + report["state"])
            revision = report["revision"]
            if simulation is None:
                check(re.fullmatch(r"[0-9]{1,4}(?:\.[0-9]{1,5}){1,4}", revision), "invalid_revision")
                case["revision"] = revision
            check(
                report["checks"] and all(c["passed"] is True for c in report["checks"]),
                "native_checks_failed",
            )
            case["warning_count"] = len(report["warnings"])
            stage = "transfer"
            with TemporaryDirectory(prefix="opencad-verify-") as folder:
                path = Path(folder) / "part0.step"
                with path.open("xb") as target:
                    case["step"] = download(rpc, query, path.name, report["files"][path.name], target)
                case["sldprt"] = download(rpc, query, "part0.SLDPRT", report["files"]["part0.SLDPRT"])
                stage = "readback"
                case["metrics"] = compare(plan, report, path)
            case["elapsed_seconds"] = round(time.monotonic() - start, 3)
            case["passed"] = all(m["passed"] for m in case["metrics"].values())
        check(all(c["passed"] for c in evidence["cases"]), "dimension_mismatch")
        for kind in ("step", "sldprt"):
            check(len({case[kind]["sha256"] for case in evidence["cases"]}) == 2, "unchanged_artifact")
        evidence["passed"] = True
    except VerificationError as exc:
        evidence["failure"] = str(exc)
    except (Exception, KeyboardInterrupt):
        # External exception messages may include machine paths, endpoint URLs or credentials.
        evidence["failure"] = f"{stage}_failed"
    finally:
        if pending:
            try:
                call(rpc, "cancel", pending)
                poll(rpc, pending, 12)
            except (Exception, KeyboardInterrupt):
                evidence["cancel_unconfirmed"] = True
        if session:
            try:
                evidence["lease_closed"] = call(rpc, "close", {"session": session})["closed"] is True
            except (Exception, KeyboardInterrupt):
                evidence["lease_closed"] = False
            if not evidence["lease_closed"]:
                evidence["passed"] = False
                evidence.setdefault("failure", "close_unconfirmed")
    with (output / "report.json").open("x", encoding="utf-8") as stream:
        json.dump(evidence, stream, indent=2, allow_nan=False)
        stream.write("\n")
    return evidence


def main():
    if os.getenv("OPENCAD_TEST_BRIDGE") != "1" or not all(
        os.getenv(k) for k in ("OPENCAD_BRIDGE_URL", "OPENCAD_BRIDGE_TOKEN")
    ):
        print(
            "Disabled. Set OPENCAD_TEST_BRIDGE=1 and provision OPENCAD_BRIDGE_URL and OPENCAD_BRIDGE_TOKEN."
        )
        return 2
    folder = ROOT / "artifacts" / "bridge-verify" / secrets.token_hex(8)
    evidence = run(folder)
    print("PASS" if evidence["passed"] else "FAIL", (folder / "report.json").relative_to(ROOT))
    if not evidence["passed"]:
        print("Check the evidence, dedicated desktop and bridge audit log before retrying.")
    return 0 if evidence["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
