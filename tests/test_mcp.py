import asyncio
import hashlib
import os
import socket
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client


@pytest.mark.asyncio
async def test_stdio(tmp_path):
    env = {"OPENCAD_HOME": str(tmp_path)}
    config = StdioServerParameters(command=sys.executable, args=["-m", "opencad.server"], env=env)
    async with stdio_client(config) as (r, w), ClientSession(r, w) as client:
        await client.initialize()
        tools = {t.name: t for t in (await client.list_tools()).tools}
        assert "plan" in tools["execute_modeling_plan"].inputSchema["properties"]
        assert len((await client.list_prompts()).prompts) >= 1
        assert len((await client.list_resources()).resources) >= 2
        assert (await client.read_resource("opencad://ir/schema")).contents

        async def call(tool, **kw):
            response = await client.call_tool(tool, kw)
            assert not response.isError, response.content[0].text
            return response.structuredContent

        plan = await call(
            "create_modeling_plan", kind="box", parameters={"width": 20, "length": 30, "height": 8}
        )
        plan["checks"] = [{"metric": "volume", "target": 4800, "tolerance": 0.01}]
        messages = []

        async def progress(i, total, msg):
            messages.append((i, total, msg))

        result = await client.call_tool(
            "execute_modeling_plan", dict(project="work", plan=plan), progress_callback=progress
        )
        assert not result.isError, result.content[0].text
        assert result.structuredContent["report"]["total"]["volume"] == pytest.approx(4800)
        assert any(i[2] == "unit" for i in messages)
        assert (await call("manage_project", operation="snapshot", project="work", name="gold"))[
            "revision"
        ] == 1
        views = await client.call_tool("render_multiview", dict(project="work", width=480))
        assert not views.isError, views.content[0].text
        assert len([x for x in views.content if x.type == "image"]) == 4
        export = await call(
            "export_manufacturing_package", project="work", formats=["step", "viewer", "inspection"]
        )
        files = Path(export["directory"])
        assert (files / "viewer.html").is_file()
        inspection = (files / "inspection.csv").read_bytes()
        assert b"volume" in inspection
        assert hashlib.sha256(inspection).hexdigest() == export["manifest"]["sha256"]["inspection.csv"]
        err = await client.call_tool("inspect_geometry", {"project": "../unsafe"})
        assert err.isError and err.structuredContent["error"]["code"] == "ValueError"


@pytest.mark.asyncio
async def test_http(tmp_path):
    token = "a" * 42
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    url = f"http://127.0.0.1:{port}/mcp"
    proc = subprocess.Popen(
        [sys.executable, "-m", "opencad.server", "--http", "--port", str(port)],
        env=os.environ | {"OPENCAD_HOME": str(tmp_path), "OPENCAD_HTTP_TOKEN": token},
    )
    try:
        async with httpx.AsyncClient(trust_env=False) as http:
            for _ in range(150):
                try:
                    assert (await http.post(url)).status_code == 401
                    break
                except httpx.TransportError:
                    await asyncio.sleep(0.1)
            http.headers.update({"Authorization": "Bearer " + token})
            assert (await http.post(url, headers={"Origin": "https://example.org"})).status_code == 403
            async with (
                streamable_http_client(url, http_client=http) as (r, w, _),
                ClientSession(r, w) as client,
            ):
                await client.initialize()
                result = await client.call_tool("capabilities", {})
                capabilities = result.structuredContent
                assert "inspection" in capabilities["export_formats"]
                assert ("fcstd" in capabilities["export_formats"]) == capabilities["freecad"]
                assert not result.isError, result.content[0].text
                assert "cylinder" in result.structuredContent["features"]
    finally:
        proc.terminate()
        proc.wait(15)


@pytest.mark.asyncio
async def test_cancel_does_not_commit(tmp_path, monkeypatch):
    from opencad.runner import run
    from opencad.store import Store

    monkeypatch.setenv("OPENCAD_HOME", str(tmp_path))
    task = asyncio.create_task(
        run(
            "execute",
            dict(
                project="a",
                plan={
                    "name": "p",
                    "features": [{"op": "mechanical", "id": "a", "args": {"kind": "planetary"}}],
                },
            ),
        )
    )
    await asyncio.sleep(0.15)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert Store().head("a") is None
