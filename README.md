# OpenCAD-MCP

[简体中文](README.zh-CN.md) · [Modeling API](docs/api.md) · [Benchmarks](bench/README.md) · [Coverage](docs/coverage.md)

Build parametric mechanical parts and assemblies with an MCP client or a JSON plan. The open engine uses CadQuery and Open CASCADE to construct B-Reps, check dimensions, rebuild projects, and export CAD files. The viewer opens locally from a single HTML file.

![Nine-component planetary reduction stage in the offline viewer](docs/viewer.png)

**Alpha 0.1.0a4.** [CI results](https://github.com/jiangdaoyu/OpenCAD-MCP/actions/workflows/ci.yml) cover the independent engine on macOS arm64, Windows x64 and Linux x64. For any revision, check the final comparison job and its [evidence](docs/qualification.md). The separate [SOLIDWORKS adapter](docs/native.md) is experimental. No commercial CAD version has passed live acceptance. The optional [editable FCStd subset](docs/freecad.md) passed a real FreeCADCmd save, edit and reopen test on Apple Silicon.

## First model

Install [uv](https://docs.astral.sh/uv/) and run the following from a checkout. The installer creates a local Python 3.13 environment, installs locked dependencies, builds a 5 mm test cube and prints the MCP executable path.

```sh
./scripts/install.sh
.venv/bin/opencad build examples/plate.json --formats step brep viewer inspection
.venv/bin/opencad build bench/cases/L3_planetary.json --formats step brep viewer png
```

On Windows use PowerShell.

```powershell
.\scripts\install.ps1
.\.venv\Scripts\opencad.exe build examples\plate.json --formats step brep viewer inspection
```

Open `viewer.html` in the returned directory. The Acceptance panel links target dimensions and measured values to the model. The [inspection sheet](docs/inspection.md) in `inspection.csv` records all six checks, including their units and deviations. The plate has two 10 mm through holes, four 6 mm corner radii and dimensional and volume checks. Keep `plan.json` to edit parameters. STEP and BREP preserve shape without the feature graph. Files stay under `OPENCAD_HOME`, which defaults to `~/.opencad`. Each successful export creates a fresh package.

For a minimal runtime installation use `python -m pip install .` in a fresh Python 3.13 environment. For a Windows desktop adapter include `.[native]` or pass `-Native` to the installer. The open engine can run without either commercial CAD or FreeCAD.

## Reproduce a mechanism

Run `python scripts/mcp_linkage.py --output artifacts/linkage` once in the activated environment. A local MCP client diagnoses a dimensional fault, adjusts the link span within specified bounds, checks the solved mechanism in five positions and exports the new position with a comparison overlay. Use a fresh output folder on subsequent runs. The [four-bar guide](docs/mates.md) explains which degrees of freedom remain after solving.

The [15 benchmark cases](bench/README.md) include a 170-solid roller conveyor with linked transport and a four-cylinder short block. Other examples show a [dimensioned drawing](docs/drawing.md) and [mass and inertia with mixed materials](docs/materials.md).

## Work from a reference

```sh
python scripts/mcp_reference.py --output artifacts/reference
opencad build examples/bolted_mount.json
```

The first command compares a [calibrated plate image](docs/photo.md) with an [analytic DXF contour](docs/dxf.md) and evaluates both against explicit design tolerances. The second exports a ten-component mount with two standard fastener sets, individual materials and a [grouped procurement schedule](docs/fasteners.md). Both examples run locally.

## Connect an agent

Use the absolute executable printed by the installer. These examples use macOS or Linux from the repository root. Registration is optional. Keep any existing configurations.

```sh
codex mcp add opencad -- "$PWD/.venv/bin/opencad-mcp"
claude mcp add --transport stdio opencad -- "$PWD/.venv/bin/opencad-mcp"
```

For Claude Desktop, open Settings → Developer → Edit Config. For Cursor, edit `.cursor/mcp.json` in a trusted project. Merge this entry in the existing `mcpServers` object and replace the path. On Windows use an absolute path with forward slashes ending in `.venv/Scripts/opencad-mcp.exe`.

```json
{
  "mcpServers": {
    "opencad": {"command": "/absolute/path/to/OpenCAD-MCP/.venv/bin/opencad-mcp", "args": []}
  }
}
```

Restart the client and request `capabilities`. Client references include [Codex](https://developers.openai.com/codex/mcp/), [Claude Code](https://code.claude.com/docs/en/mcp), [Claude Desktop](https://modelcontextprotocol.io/docs/develop/connect-local-servers) and [Cursor](https://cursor.com/docs/context/mcp).

For an optional local HTTP client, provision a random secret of at least 32 ASCII characters in `OPENCAD_HTTP_TOKEN`. Run `opencad-mcp --http --port 8787` and use `http://127.0.0.1:8787/mcp` with the HTTP Authorization bearer header. Browser origins are rejected. The authenticated Windows service uses a different endpoint and credential. Review [security](SECURITY.md) before enabling either service.

## Try this prompt

> Create a new project called reducer. Use the planetary library model with 18 sun teeth, 18 teeth per planet, three planets and transverse module 1.5 mm. Validate the ring face width at 10 ± 0.01 mm. Show the component list and four views. Check interference at 0° and 42° input angle. Save a snapshot and export STEP, BREP and an offline viewer. List assumptions and any failed checks.

The agent interprets open-ended requirements. Tools extract named dimensions, measure calibrated segments, fit axis-aligned plates, reconstruct planar DXF profiles and propose bounded repairs. A single image cannot determine hidden features. No structural, thermal or CFD solver is included.

## Reference

| Task | Entry point |
|---|---|
| Inspect installation or schema | `opencad doctor`, `opencad capabilities`, `opencad schema` |
| Validate without saving | `opencad validate examples/shared.json` |
| Export a previous overlay | `opencad history mount_plate`, then `opencad export mount_plate --formats viewer --previous 1` using an actual revision ID |
| Author plans | [API](docs/api.md), [tools and operations](docs/signatures.md), [examples](examples) |
| Choose a part or process | [Mechanics](docs/mechanics.md), [fabrication](docs/fabrication.md), [viewer](docs/viewer.md) |
| Verify behavior | [CAD-Bench](bench/README.md), [platform qualification](docs/qualification.md), [coverage](docs/coverage.md), [contributing](CONTRIBUTING.md) |
| Review design decisions | [Architecture](ARCHITECTURE.md), [research](docs/research.md), [native API review](docs/native-research.md) |

Original code is licensed under [Apache-2.0](LICENSE). See [third-party notices](THIRD_PARTY_NOTICES). Independent project. Check assumptions, tolerances and generated drawings before any production use.
