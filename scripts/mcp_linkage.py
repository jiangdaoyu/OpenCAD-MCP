"""Exercise the four-bar design with a real MCP stdio client and a private project store."""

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


async def demonstrate(client, root):
    calls = []
    project = "linkage"

    async def tool(name, /, **arguments):
        response = await client.call_tool(name, arguments)
        if response.isError:
            raise ValueError(f"{name} failed: {response.content[0].text}")
        data = response.structuredContent
        images = [
            base64.b64decode(item.data, validate=True)
            for item in response.content
            if item.type == "image"
        ]
        if name == "render_multiview":
            require(len(images) == 4, "missing view")
            hashes = data["manifest"]["sha256"]
            for view, raw in zip(("front", "side", "top", "iso"), images, strict=True):
                require(hashlib.sha256(raw).hexdigest() == hashes[view + ".png"], "image mismatch")
                require(data["manifest"]["views"][view]["mm_per_pixel"] > 0, "missing image calibration")
        if "directory" in data:
            directory = Path(data["directory"]).resolve()
            require(directory.parent == root, "package is outside isolated project")
            for key, expected in data["manifest"]["sha256"].items():
                require(
                    Path(key).name == key
                    and hashlib.sha256((directory / key).read_bytes()).hexdigest() == expected,
                    "export digest mismatch",
                )
            data["directory"] = directory.name
        calls.append(dict(tool=name, inputs=arguments, result=data, images=len(images)))
        print(name, flush=True)
        return data

    plan = json.loads((ROOT / "examples/four_bar.json").read_text(encoding="utf-8"))
    plan["parameters"]["span"] = 48.5
    plan["checks"][1]["target"] = 58.0
    diagnosed = await tool("diagnose_model_failure", plan=plan)
    require(
        not diagnosed["valid"] and not diagnosed["report"]["checks"][1]["passed"], "fault undetected"
    )
    fixed = await tool(
        "repair_model", plan=plan, adjustment=dict(parameter="span", lower=45, upper=55, check_index=1)
    )
    require(abs(fixed["plan"]["parameters"]["span"] - 50) < 1e-6, "incorrect linkage span")
    require(
        all(
            all(row.get(k) == v for k, v in given.items())
            for row, given in zip(fixed["plan"]["checks"], plan["checks"], strict=True)
        ),
        "target changed",
    )
    valid = await tool("validate_modeling_plan", plan=fixed["plan"])
    require(valid["valid"], "proposal failed")
    initial = await tool(
        "execute_modeling_plan",
        project=project,
        plan=fixed["plan"],
        create_only=True,
        request_id="first",
    )
    await tool("manage_project", project=project, operation="snapshot", name="nominal")
    await tool("inspect_feature_tree", project=project)
    frames = await tool(
        "sample_motion", project=project, parameter="angle", values=[25, 45, 60, 85, 110]
    )
    for frame in frames["frames"]:
        require(frame["mate_solution"]["dof"] == 0 and not frame["interference"], "invalid pose")
        theta = math.radians(frame["value"])
        expected = (25 + 20 * math.cos(theta), 20 * math.sin(theta), 9.5)
        require(math.dist(expected, frame["centers"]["coupler"]) < 1e-5, "wrong branch")
    await tool("render_multiview", project=project, width=960)
    after = await tool("rebuild", project=project, parameters={"angle": 85})
    state = await tool("inspect_geometry", project=project)
    require(state["mate_solution"]["rank"] == 12, "mechanism is singular")
    verify = await tool("verify_dimensions", project=project)
    require(all(row["passed"] for row in verify["checks"]), "dimension failure")
    contacts = await tool("check_assembly_interference", project=project)
    require(not contacts["interference"], "overlap")
    delta = await tool(
        "compare_models",
        project=project,
        other=project,
        revision=initial["id"],
        other_revision=after["id"],
    )
    require(delta["landmark_distance_mm"]["coupler"] > 1, "unchanged linkage")
    result = await tool(
        "export_manufacturing_package",
        project=project,
        formats=["step", "brep", "viewer", "png", "inspection"],
        previous=initial["id"],
    )
    (root / "roundtrip.json").write_text(
        json.dumps(calls, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    print(root / result["directory"] / "viewer.html")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, default=ROOT / "artifacts/linkage")
    folder = parser.parse_args().output.resolve()
    folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    config = StdioServerParameters(
        command=sys.executable, args=["-m", "opencad.server"], env={"OPENCAD_HOME": str(folder)}
    )
    async with stdio_client(config) as (r, w), ClientSession(r, w) as client:
        await client.initialize()
        await demonstrate(client, folder)


if __name__ == "__main__":
    asyncio.run(main())
