"""Local CLI. Unlike MCP tools the trusted operator supplies a plan filename."""

import argparse
import asyncio
import json
import platform
import sys
from importlib.metadata import version
from pathlib import Path

from .ir import Plan
from .runner import run


async def execute(args):
    if args.command == "schema":
        return Plan.model_json_schema()
    if args.command in ("capabilities", "doctor"):
        info = await run("capabilities", {})
        if args.command == "capabilities" or "error" in info:
            return info
        info = info["result"]
        smoke = await run(
            "validate",
            dict(
                plan={
                    "name": "doctor",
                    "features": [
                        {"id": "cube", "op": "box", "args": {"length": 5, "width": 5, "height": 5}}
                    ],
                    "checks": [{"metric": "volume", "target": 125, "tolerance": 1e-7}],
                }
            ),
        )
        if "error" in smoke:
            return smoke
        if not smoke["result"]["valid"]:
            return {"error": "OCCT volume mismatch"}
        return dict(
            platform=platform.system(),
            arch=platform.machine(),
            python=platform.python_version(),
            cadquery=info["cadquery"],
            ocp=version("cadquery-ocp"),
            mcp=version("mcp"),
            library=len(info["library"]),
            freecad_command=info["freecad"],
            bridge_configured=info["solidworks"]["configured"],
            test_cube_mm3=smoke["result"]["report"]["total"]["volume"],
        )
    if args.command == "history":
        return await run("history", dict(project=args.project))
    if args.command == "export":
        return await run(
            "export", dict(project=args.project, formats=args.formats, previous=args.previous)
        )
    payload = json.loads(args.plan.read_text(encoding="utf-8"))
    plan = Plan.model_validate(payload.get("plan", payload))
    if args.command == "validate":
        return await run("validate", dict(plan=plan.model_dump(mode="json")))
    project = args.project or plan.name
    revision = await run(
        "execute", dict(project=project, plan=plan.model_dump(mode="json"), token=args.request_id)
    )
    if "error" in revision:
        return revision
    return await run(
        "export", dict(project=project, revision=revision["result"]["id"], formats=args.formats)
    )


def main():
    parser = argparse.ArgumentParser(prog="opencad")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ["doctor", "schema", "capabilities", "build", "validate", "export", "history"]:
        sub = commands.add_parser(name)
        if name in ("build", "validate"):
            sub.add_argument("plan", type=Path)
        if name == "build":
            sub.add_argument("--project")
            sub.add_argument("--request-id")
        if name in ("export", "history"):
            sub.add_argument("project")
        if name in ("build", "export"):
            sub.add_argument("--formats", nargs="+")
        if name == "export":
            sub.add_argument("--previous", type=int)
    try:
        result = asyncio.run(execute(parser.parse_args()))
        output = result.get("result", result)
        print(json.dumps(output, indent=2, ensure_ascii=False))
        if "error" in result or output.get("valid") is False:
            sys.exit(1)
    except Exception as e:
        print(json.dumps({"error": str(e)}), file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
