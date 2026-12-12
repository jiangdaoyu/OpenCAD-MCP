"""Recover the same section from a calibrated PNG and exact DXF through MCP stdio."""

import argparse
import asyncio
import base64
import hashlib
import json
import math
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


async def verify(client, folder):
    history = []

    async def call(tool, /, **kw):
        reply = await client.call_tool(tool, kw)
        require(not reply.isError, reply.content[0].text[:400])
        result = reply.structuredContent
        if "directory" in result:
            path = Path(result["directory"]).resolve()
            require(path.parent == folder, "unexpected directory")
            for name, digest in result["manifest"]["sha256"].items():
                require(
                    Path(name).name == name
                    and hashlib.sha256((path / name).read_bytes()).hexdigest() == digest,
                    "file hash mismatch",
                )
            result["directory"] = path.name
        history.append(dict(tool=tool, result=result))
        print(tool, flush=True)
        return result

    source = json.loads((ROOT / "examples/drawing_mount.json").read_text(encoding="utf-8"))
    rec = await call("execute_modeling_plan", project="source", plan=source, create_only=True)
    files = await call("export_manufacturing_package", project="source", formats=["drawing", "dxf"])
    images = await client.call_tool("render_multiview", dict(project="source", width=1920))
    require(not images.isError, "render failed")
    top = next(
        i
        for i in images.content
        if i.type == "image"
        and hashlib.sha256(base64.b64decode(i.data, validate=True)).hexdigest()
        == images.structuredContent["manifest"]["sha256"]["top.png"]
    )
    view = images.structuredContent["manifest"]["views"]["top"]
    history.append(
        dict(tool="render_multiview", top=view, hashes=images.structuredContent["manifest"]["sha256"])
    )
    # The 60 mm pitch and 22 mm thickness come from the drawing requirements.
    photo = dict(
        png_or_jpeg_base64=top.data, view=view, thickness_mm=22, calibration=[[444, 720], [1476, 720]]
    )
    conflict = await call("fit_reference_plate", **photo, scale_mm=61)
    require(
        conflict["status"] == "ambiguous" and conflict["plan"] is None, "scale mismatch was accepted"
    )
    fit = await call("fit_reference_plate", **photo, scale_mm=60)
    require(fit["status"] == "candidate" and len(fit["holes"]) == 2, "plate not recognized")
    # Use fixed design targets, never the estimates themselves, for acceptance.
    design = [
        dict(metric=axis, target=nominal, tolerance=tol)
        for axis, nominal, tol in (("x", 96, 0.02), ("y", 56, 0.02), ("z", 22, 0.01))
    ]
    for x in (18, 78):
        design.append(
            dict(
                metric="diameter",
                selector=dict(geometry="CYLINDER", near=[x + 8, 28, 11]),
                target=16,
                tolerance=0.01,
            )
        )
    proposal = fit["plan"] | {"checks": design}
    estimate = await call("validate_modeling_plan", plan=proposal)
    require(
        max(row["error"] for row in estimate["report"]["checks"]) < 0.25, "estimate outside review range"
    )
    dxf = (folder / files["directory"] / "section.dxf").read_bytes()
    imported = await call(
        "import_dxf_profile", dxf_base64=base64.b64encode(dxf).decode(), thickness_mm=22
    )
    require(imported["source_sha256"] == hashlib.sha256(dxf).hexdigest(), "wrong DXF provenance")
    exact = imported["plan"]
    exact["checks"].extend(design)
    checked = await call("validate_modeling_plan", plan=exact)
    require(checked["valid"], "dimensional mismatch in vector reconstruction")
    restored = await call("execute_modeling_plan", project="recovered", plan=exact, create_only=True)
    before, after = rec["report"]["total"], restored["report"]["total"]
    errors = {key: abs(before[key] - after[key]) for key in ("volume", "area", "x", "y", "z")}
    errors["center_mm"] = math.dist(before["center"], after["center"])
    require(max(errors.values()) < 1e-5, "geometry drift")
    output = await call(
        "export_manufacturing_package", project="recovered", formats=["step", "brep", "viewer", "png"]
    )
    summary = dict(
        dxf=files["directory"],
        recovered=output["directory"],
        image_accepted=estimate["valid"],
        image_checks=estimate["report"]["checks"],
        vector_checks=checked["report"]["checks"],
        reconstruction_errors=errors,
        calls=history,
    )
    (folder / "reference.json").write_text(
        json.dumps(summary, allow_nan=False, indent=2) + "\n", encoding="utf-8"
    )
    print(
        json.dumps(
            {
                k: v
                for k, v in summary.items()
                if k in ("recovered", "image_accepted", "reconstruction_errors")
            }
        )
    )


async def main():
    p = argparse.ArgumentParser()
    p.add_argument("--output", type=Path, default=ROOT / "artifacts/reference")
    folder = p.parse_args().output.resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    config = StdioServerParameters(
        command=sys.executable, args=["-m", "opencad.server"], env={"OPENCAD_HOME": str(folder)}
    )
    async with stdio_client(config) as (r, w), ClientSession(r, w) as client:
        await client.initialize()
        await verify(client, folder)


if __name__ == "__main__":
    asyncio.run(main())
