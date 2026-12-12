"""The HTTP/TLS stack is real. No test in this module drives a SOLIDWORKS desktop."""

import base64
import datetime
import hashlib
import ipaddress
import json
import secrets
import socket
import sys
import threading
import time

import httpx
import pytest
import uvicorn
from starlette.testclient import TestClient

from opencad.native import read_artifact, request
from opencad.native.protocol import CHUNK, MAX_REQUEST, credentials, validate_host
from opencad.native.service import Bridge, execute

PLAN = {
    "name": "Plate",
    "parameters": {"length": 40},
    "features": [{"id": "block", "op": "box", "args": {"length": "=length", "width": 20, "height": 8}}],
    "exports": ["step"],
}
DATA = b"mock output only." * 30000


def simulated_job(spec, folder, cancel, timeout, notify):
    assert spec["parts"]["block"]["height"] == 8
    (folder / "part0.step").write_bytes(DATA)
    return "done", {"files": ["part0.step"]}


@pytest.fixture
def auth(monkeypatch):
    token = secrets.token_urlsafe(32)
    monkeypatch.setenv("OPENCAD_BRIDGE_TOKEN", token)
    return {"Authorization": f"Bearer {token}"}


def rpc(client, action, status=200, **data):
    response = client.post("/v1/" + action, json=data)
    assert response.status_code == status, response.text
    return response.json()


def poll(call, **query):
    for _ in range(200):
        result = call("status", **query)
        if result["state"] not in ("queued", "running", "cancelling"):
            return result
        time.sleep(0.01)
    pytest.fail("Bridge did not complete simulated operation")


def test_protocol(auth, tmp_path):
    bridge = Bridge(tmp_path, simulated_job)
    with TestClient(bridge.app(), headers=auth) as client:
        assert rpc(client, "capabilities")["protocol"] == 1
        session = rpc(client, "open")["session"]
        data = {"session": session, "request_id": "job-1", "plan": PLAN}
        query = {"session": session, "job": rpc(client, "submit", **data)["job"]}
        assert rpc(client, "submit", **data)["job"] == query["job"]
        rpc(client, "submit", 409, **{**data, "plan": {**PLAN, "name": "Other"}})
        report = poll(lambda name, **payload: rpc(client, name, **payload), **query)
        assert report["state"] == "done"
        wrong = rpc(client, "open")["session"]
        rpc(client, "status", 404, session=wrong, job=query["job"])
        rpc(client, "download", 422, **query, name="../../audit.jsonl")
        rpc(client, "download", 404, **query, name="part1.step")
        rpc(client, "download", 416, **query, name="part0.step", offset=len(DATA))
        chunk = rpc(client, "download", **query, name="part0.step")
        assert chunk["next_offset"] == CHUNK
        last = rpc(client, "download", **query, name="part0.step", offset=chunk["next_offset"])
        assert last["next_offset"] is None
        assert base64.b64decode(chunk["base64"]) + base64.b64decode(last["base64"]) == DATA
        assert chunk["sha256"] == hashlib.sha256(DATA).hexdigest()
        path = tmp_path / query["job"] / "part0.step"
        path.write_bytes(b"changed")
        rpc(client, "download", 409, **query, name="part0.step")
        rpc(client, "close", session=session)
        assert not path.exists()
        rpc(client, "status", 404, **query)
    log = (tmp_path / "audit.jsonl").read_text()
    assert all(s not in log for s in (credentials(), session, PLAN["name"]))
    assert {"submitted", "finished", "download", "closed"} <= {
        json.loads(line)["event"] for line in log.splitlines()
    }


def test_access_and_limits(tmp_path, auth):
    with TestClient(Bridge(tmp_path, simulated_job).app()) as client:
        rpc(client, "open", 401)
        client.headers.update(auth)
        assert (
            client.post("/v1/open", headers={"Origin": "https://example.org"}, json={}).status_code
            == 403
        )
        assert client.post("/v1/open", content=b"{}").status_code == 415
        rpc(client, "exec", 404)
        rpc(client, "open", 422, token="unsafe")
        rpc(client, "open", 413, oversized="a" * MAX_REQUEST)
        session = rpc(client, "open")["session"]
        rpc(client, "submit", 422, session=session, plan={**PLAN, "exports": ["brep"]})
        rpc(client, "submit", 422, session=session, plan=PLAN, options={"directory": "/tmp"})
        rpc(client, "submit", 422, session=session, plan={**PLAN, "parameters": {"length": "=1/0"}})
        rpc(client, "submit", 422, session=session, plan={**PLAN, "parameters": {"length": "=1 +"}})


def test_serial_cancel_recover_and_expire(tmp_path, auth):
    entered = threading.Event()
    runs = []

    def runner(spec, folder, cancel, timeout, notify):
        runs.append(folder.name)
        if len(runs) == 1:
            notify({"stage": "part", "parts_complete": 0, "parts_total": 1})
            entered.set()
            assert cancel.wait(5)
            return "cancelled", {}
        if len(runs) == 2:
            return "timeout", {}
        return simulated_job(spec, folder, cancel, timeout, notify)

    bridge = Bridge(tmp_path, runner)
    with TestClient(bridge.app(), headers=auth) as client:
        session = rpc(client, "open")["session"]

        def enqueue(key):
            res = rpc(client, "submit", session=session, plan=PLAN, request_id=key)
            return {"job": res["job"], "session": session}

        active = enqueue("first")
        assert entered.wait(2)
        assert rpc(client, "status", **active)["progress"]["stage"] == "part"
        queued = enqueue("second")
        assert rpc(client, "status", **queued)["state"] == "queued"
        rpc(client, "close", 409, session=session)
        assert rpc(client, "cancel", **queued)["state"] == "cancelled"
        rpc(client, "cancel", **active)

        def call(name, **kw):
            return rpc(client, name, **kw)

        assert poll(call, **active)["state"] == "cancelled"
        assert poll(call, **enqueue("third"))["state"] == "timeout"
        done = enqueue("fourth")
        assert poll(call, **done)["state"] == "done"
        assert len(runs) == 3
        bridge.sessions[session].touched -= bridge.ttl + 1
        rpc(client, "status", 404, **done)
        assert not (tmp_path / done["job"]).exists()


@pytest.mark.parametrize(
    ("address", "tls", "ok"),
    [
        ("127.0.0.1", False, True),
        ("192.168.1.1", True, True),
        ("10.1.2.3", False, False),
        ("0.0.0.0", True, False),
        ("169.254.1.10", True, False),
        ("example.org", True, False),
        ("8.8.8.8", True, False),
        ("172.16.2.1", True, True),
        ("::1", False, False),
    ],
)
def test_bind_policy(address, tls, ok):
    if ok:
        validate_host(address, tls)
    else:
        with pytest.raises(ValueError):
            validate_host(address, tls)


def test_fixed_endpoint(monkeypatch):
    monkeypatch.delenv("OPENCAD_BRIDGE_TOKEN", raising=False)
    with pytest.raises(ValueError):
        credentials()
    for url in (
        "http://10.1.2.3:10",
        "https://localhost:10",
        "https://a@127.0.0.1:10",
        "http://127.0.0.1:10/job",
    ):
        monkeypatch.setenv("OPENCAD_BRIDGE_URL", url)
        with pytest.raises(ValueError):
            request("open")


@pytest.mark.skipif(sys.platform == "win32", reason="No real COM access in the offline Windows job")
def test_isolated_process_no_windows(tmp_path):
    state, info = execute({}, tmp_path, threading.Event(), 10)
    assert state == "failed" and "pywin32" in info["error"]


def test_loopback_https(monkeypatch, tmp_path, auth):
    """Self-signed certificate and private key exist only for this temporary loopback test."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.datetime.now(datetime.UTC)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "local bridge test")])
    san = x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(minutes=1))
        .not_valid_after(now + datetime.timedelta(minutes=5))
        .add_extension(san, critical=False)
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    keyfile = tmp_path / "test.key"
    certfile = tmp_path / "test.crt"
    keyfile.write_bytes(
        key.private_bytes(pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    certfile.write_bytes(cert.public_bytes(pem))
    app = Bridge(tmp_path, simulated_job).app()
    cfg = uvicorn.Config(
        app, ssl_certfile=str(certfile), ssl_keyfile=str(keyfile), log_level="error", ws="none"
    )
    server = uvicorn.Server(cfg)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            for _ in range(200):
                if server.started:
                    break
                time.sleep(0.02)
            assert server.started
            monkeypatch.setenv("OPENCAD_BRIDGE_URL", f"https://127.0.0.1:{port}")
            monkeypatch.delenv("OPENCAD_BRIDGE_CA", raising=False)
            with pytest.raises(httpx.ConnectError):
                request("open")
            monkeypatch.setenv("OPENCAD_BRIDGE_CA", str(certfile))
            session = request("open")["session"]
            data = {"session": session, "plan": PLAN}
            query = {"session": session, "job": request("submit", data)["job"]}
            done = poll(lambda name, **kw: request(name, kw), **query)
            assert done["state"] == "done"
            assert request("download", {**query, "name": "part0.step"})["next_offset"] == CHUNK
            assert read_artifact(session, query["job"], "part0.step") == DATA
            assert request("close", {"session": session})["closed"]
        finally:
            server.should_exit = True
            thread.join(5)
            assert not thread.is_alive()


def slow_simulator(pipe, spec, folder, abort):
    pipe.send(("progress", {"stage": "waiting"}))
    abort.wait(3)
    pipe.send(("failed", {"error": "aborted"}))
    pipe.close()


def test_spawned_worker_timeout(monkeypatch, tmp_path):
    from opencad.native import worker

    monkeypatch.setattr(worker, "run_worker", slow_simulator)
    updates = []
    state, _ = execute({}, tmp_path, threading.Event(), 0.25, updates.append)
    assert state == "timeout"


def test_revision_isolated_fork_and_digest_guard(auth, tmp_path):
    calls = []

    def runner(spec, folder, cancel, timeout, notify):
        calls.append(folder)
        part = folder / "part0.SLDPRT"
        if "revise" in spec:
            assert (folder / "source.SLDPRT").read_bytes() == b"simulation parent"
            assert "session" not in spec["revise"]
            assert spec["revise"]["depths_mm"] == {"oc_0_block": 10}
            part.write_bytes(b"simulation child")
        else:
            part.write_bytes(b"simulation parent")
        return "done", {
            "files": [part.name],
            "native_mode": "solid",
            "measurements": {"block": {}},
            "features": [
                {"native": "oc_0_block", "operation": "extrude", "part": 0, "edits": ["depth_mm"]}
            ],
        }

    with TestClient(Bridge(tmp_path, runner).app(), headers=auth) as client:

        def wait(job):
            return poll(lambda action, **data: rpc(client, action, **data), session=session, job=job)

        session = rpc(client, "open")["session"]
        parent = wait(rpc(client, "submit", session=session, plan=PLAN)["job"])
        revision = {
            "session": session,
            "source_job": parent["job"],
            "part": 0,
            "source_sha256": parent["files"]["part0.SLDPRT"]["sha256"],
            "depths_mm": {"oc_0_block": 10},
            "checks": [{"metric": "z", "target": 10, "tolerance": 0.01}],
        }
        wrong = rpc(client, "open")["session"]
        for code, changes in [
            (404, {"session": wrong}),
            (404, {"part": 1}),
            (409, {"source_sha256": "0" * 64}),
            (422, {"source_job": "../../other"}),
            (422, {"path": "external.SLDPRT"}),
            (422, {"depths_mm": {"oc_1_unknown": 10}}),
            (422, {"depths_mm": {"oc_0_block": 0}}),
            (422, {"depths_mm": {}}),
            (422, {"checks": []}),
            (422, {"new_configuration": "B", "activate_configuration": "A"}),
            (422, {"radii_mm": {"oc_0_block": 4}}),
        ]:
            rpc(client, "revise", code, **{**revision, **changes})
        child = wait(rpc(client, "revise", **revision)["job"])
        assert child["state"] == "done"
        assert child["job"] == rpc(client, "revise", **revision)["job"]
        assert len(calls) == 2
        assert (calls[1] / "part0.SLDPRT").read_bytes() == b"simulation child"
        assert not (calls[1] / "source.SLDPRT").exists()
        source = calls[0] / "part0.SLDPRT"
        assert source.read_bytes() == b"simulation parent"
        source.write_bytes(b"simulation tamper")
        failed = wait(rpc(client, "revise", **revision, request_id="after-tamper")["job"])
        assert failed["state"] == "failed" and "files" not in failed
        assert len(calls) == 2 and not (tmp_path / failed["job"]).exists()
