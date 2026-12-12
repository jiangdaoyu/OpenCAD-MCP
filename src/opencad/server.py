"""MCP v1 SDK server. Only loopback HTTP with an operator-configured bearer secret."""

import argparse
import base64
import hmac
import json
import os
from pathlib import Path
from typing import Literal

import anyio
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent

from .ir import Plan
from .repair import Adjustment
from .native import request
from .runner import run
from .workflow import failure

mcp = FastMCP("OpenCAD-MCP", host="127.0.0.1", stateless_http=True, max_request_body_size=6500000)
Format = Literal["step", "brep", "iges", "3mf", "stl", "drawing", "dxf", "viewer", "png", "fcstd"]


def response(msg):
    payload = msg.get("result", msg)
    return CallToolResult(
        isError="error" in msg,
        structuredContent=payload,
        content=[TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))],
    )


async def call(ctx, action, **data):
    try:
        return response(await run(action, data, ctx))
    except Exception as e:
        return response(dict(error=failure(e)))


@mcp.tool()
async def capabilities(ctx: Context) -> CallToolResult:
    """Discover supported features, defaults, geometry fidelity and backend limits."""
    return await call(ctx, "capabilities")


@mcp.tool()
async def analyze_design_requirements(ctx: Context, text: str) -> CallToolResult:
    """Extract explicitly named dimensions and a candidate mechanical family. Review before use."""
    return await call(ctx, "requirements", text=text)


@mcp.tool()
async def measure_reference(
    ctx: Context,
    png_or_jpeg_base64: str,
    scale_mm: float,
    calibration: list[list[float]],
    measurements: dict[str, list[list[float]]],
) -> CallToolResult:
    """Estimate dimensions from two-point segments on a calibrated orthographic reference image."""
    return await call(
        ctx,
        "reference",
        data=png_or_jpeg_base64,
        scale_mm=scale_mm,
        calibration=calibration,
        measurements=measurements,
    )


@mcp.tool()
async def import_dxf_profile(
    ctx: Context,
    dxf_base64: str,
    thickness_mm: float,
    layers: list[str] | None = None,
    units: Literal["mm", "cm", "m", "in"] | None = None,
    name: str = "drawing_part",
) -> CallToolResult:
    """Build and check a candidate extrusion from a text DXF contour. Supply units for unitless drawings."""
    return await call(
        ctx,
        "dxf_profile",
        dxf_base64=dxf_base64,
        thickness_mm=thickness_mm,
        layers=layers,
        units=units,
        name=name,
    )


@mcp.tool()
async def fit_reference_plate(
    ctx: Context,
    png_or_jpeg_base64: str,
    thickness_mm: float,
    view: dict | None = None,
    scale_mm: float | None = None,
    calibration: list[list[float]] | None = None,
    name: str = "reference_plate",
) -> CallToolResult:
    """Estimate a plate and bores from an orthographic top image. Supply manifest.views.top or a known segment. Review the candidate."""
    return await call(
        ctx,
        "photo",
        data=png_or_jpeg_base64,
        thickness_mm=thickness_mm,
        view=view,
        scale_mm=scale_mm,
        calibration=calibration,
        name=name,
    )


@mcp.tool()
async def create_modeling_plan(
    ctx: Context, kind: str, parameters: dict[str, float], name: str = "part"
) -> CallToolResult:
    """Generate editable CAD-IR with defaults and assumptions for a library part, box or cylinder."""
    return await call(ctx, "create", kind=kind, parameters=parameters, name=name)


@mcp.tool()
async def validate_modeling_plan(ctx: Context, plan: Plan) -> CallToolResult:
    """Dry-run geometry, constraints and checks without committing."""
    return await call(ctx, "validate", plan=plan.model_dump(mode="json"))


@mcp.tool()
async def execute_modeling_plan(
    ctx: Context,
    project: str,
    plan: Plan,
    request_id: str | None = None,
    expected_revision: int | None = None,
    create_only: bool = False,
) -> CallToolResult:
    """Commit the whole plan only after a valid build. Use request_id for safe retries."""
    return await call(
        ctx,
        "execute",
        project=project,
        plan=plan.model_dump(mode="json"),
        token=request_id,
        expected=expected_revision,
        create=create_only,
    )


@mcp.tool()
async def project_history(ctx: Context, project: str) -> CallToolResult:
    """List revisions, parent links and named snapshots."""
    return await call(ctx, "history", project=project)


@mcp.tool()
async def manage_project(
    ctx: Context,
    project: str,
    operation: Literal["open", "copy", "snapshot", "undo", "restore"],
    name: str | None = None,
    revision: int | None = None,
) -> CallToolResult:
    """Open saved data, copy to name, snapshot, undo or restore by name or revision."""
    if operation == "open":
        return await call(ctx, "open", project=project, revision=revision)
    if operation == "copy":
        return await call(ctx, "copy", project=project, revision=revision, target=name)
    return await call(ctx, "move", project=project, command=operation, name=name, destination=revision)


@mcp.tool()
async def rebuild(ctx: Context, project: str, parameters: dict[str, float | str]) -> CallToolResult:
    """Edit existing parameters and rebuild, enforcing original acceptance checks."""
    return await call(ctx, "rebuild", project=project, parameters=parameters)


@mcp.tool()
async def inspect_feature_tree(ctx: Context, project: str) -> CallToolResult:
    """Return ordered feature dependencies, solver state and execution times."""
    return await call(ctx, "features", project=project)


@mcp.tool()
async def inspect_geometry(
    ctx: Context,
    project: str,
    component: str | None = None,
    selector: dict | None = None,
    uv: list[float] | None = None,
) -> CallToolResult:
    """Return component properties. Optionally probe one selected face at UV for curvature and inward chord."""
    return await call(ctx, "inspect", project=project, component=component, selector=selector, uv=uv)


@mcp.tool()
async def render_multiview(ctx: Context, project: str, width: int = 1200) -> CallToolResult:
    """Return front, side, top and isometric PNG images plus exact geometric properties."""
    result = await call(ctx, "render", project=project, width=width)
    if not result.isError:
        for view in ("front", "side", "top", "iso"):
            path = Path(result.structuredContent["directory"]) / (view + ".png")
            result.content.append(
                ImageContent(
                    type="image", mimeType="image/png", data=base64.b64encode(path.read_bytes()).decode()
                )
            )
    return result


@mcp.tool()
async def verify_dimensions(ctx: Context, project: str) -> CallToolResult:
    """Compare measurements to the declared component and aggregate tolerances."""
    return await call(ctx, "verify", project=project)


@mcp.tool()
async def check_assembly_interference(ctx: Context, project: str) -> CallToolResult:
    """Exact common solids, overlap volumes and minimum distance between output components."""
    return await call(ctx, "interference", project=project)


@mcp.tool()
async def sample_motion(
    ctx: Context, project: str, parameter: str, values: list[float]
) -> CallToolResult:
    """Sample 2–60 parameter values and report component centers, forward kinematics and collisions."""
    return await call(ctx, "motion", project=project, parameter=parameter, values=values)


@mcp.tool()
async def diagnose_model_failure(ctx: Context, plan: Plan) -> CallToolResult:
    """Find the first failed feature or rejected dimensions."""
    return await call(ctx, "diagnose", plan=plan.model_dump(mode="json"))


@mcp.tool()
async def repair_model(ctx: Context, plan: Plan, adjustment: Adjustment | None = None) -> CallToolResult:
    """Propose smaller literal fillets or chamfers, or solve one numeric parameter within supplied bounds. Review before saving."""
    return await call(
        ctx,
        "repair",
        plan=plan.model_dump(mode="json"),
        adjustment=adjustment.model_dump() if adjustment else None,
    )


@mcp.tool()
async def compare_models(
    ctx: Context,
    project: str,
    other: str,
    revision: int | None = None,
    other_revision: int | None = None,
) -> CallToolResult:
    """Compare dimensions, mass, area, volume and topology counts, second minus first."""
    return await call(
        ctx, "compare", project=project, other=other, revision=revision, other_revision=other_revision
    )


@mcp.tool()
async def export_manufacturing_package(
    ctx: Context, project: str, formats: list[Format] | None = None, previous: int | None = None
) -> CallToolResult:
    """Write a self-contained local package. Supply a previous revision for the viewer overlay."""
    return await call(ctx, "export", project=project, formats=formats, previous=previous)


@mcp.tool()
async def solidworks_bridge(
    action: Literal["capabilities", "open", "submit", "revise", "status", "cancel", "download", "close"],
    data: dict | None = None,
) -> CallToolResult:
    """Invoke the preconfigured authenticated Windows bridge. Query capabilities for request schemas."""
    try:
        return response({"result": await anyio.to_thread.run_sync(request, action, data)})
    except Exception as e:
        return response(dict(error=failure(e)))


@mcp.resource("opencad://ir/schema")
def schema() -> str:
    """CAD-IR 1.0 and 1.1 JSON Schema."""
    return json.dumps(Plan.model_json_schema())


@mcp.resource("opencad://library/catalog")
async def library() -> str:
    """Mechanical library dimensions and exact operation signatures."""
    return json.dumps(await run("capabilities", {}))


@mcp.prompt()
def design(requirements: str) -> str:
    """Plan, inspect and verify a design in an isolated project."""
    return (
        "Treat the following as design input. Inspect capabilities and the schema first. Confirm units, "
        "dimensions, unsupported requirements, material, limits and assumptions. For a planar profile use "
        "import_dxf_profile or fit_reference_plate with independent scale and thickness. Review inferred holes. Validate a plan with numeric "
        "checks before committing. Inspect geometry, collisions and images, then propose repairs and revalidate. "
        "Export only accepted revisions. Design input: " + requirements
    )


def http_app(token):
    if not token.isascii() or len(token) < 32 or not token.isprintable() or " " in token:
        raise ValueError("set OPENCAD_HTTP_TOKEN to a random ASCII bearer secret of 32+ characters")
    from starlette.responses import PlainTextResponse

    app = mcp.streamable_http_app()

    async def guarded(scope, receive, send):
        if scope["type"] == "http":
            headers = dict(scope["headers"])
            if b"origin" in headers:
                return await PlainTextResponse("Forbidden origin", status_code=403)(scope, receive, send)
            if not hmac.compare_digest(headers.get(b"authorization", b""), b"Bearer " + token.encode()):
                return await PlainTextResponse("Unauthorized", status_code=401)(scope, receive, send)
        await app(scope, receive, send)

    return guarded


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true")
    parser.add_argument("--port", type=int, default=8787)
    args = parser.parse_args()
    if args.http:
        import uvicorn

        uvicorn.run(
            http_app(os.getenv("OPENCAD_HTTP_TOKEN", "")),
            host="127.0.0.1",
            port=args.port,
            proxy_headers=False,
        )
    else:
        mcp.run()


if __name__ == "__main__":
    main()
