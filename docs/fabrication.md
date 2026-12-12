# Sheet developments, bore tables and stock cut lists

Request `dxf` in a manufacturing package. The exporter adds the following items to the usual section drawing, BOM and manifest. Coordinates and lengths are in millimetres.

| File | When included | Contents |
| --- | --- | --- |
| `holes.csv` | Every DXF package | One row per complete cylindrical bore segment, with component name, diameter, axial length and two end centres in assembly coordinates. An empty result contains the header. |
| `sheets.dxf` | A named `sheet_enclosure` output or rigid instance | Flat outlines and through vents on layer `CUT`, bend centre lines on layer `BEND`. |
| `sheet_blanks.csv` | Alongside `sheets.dxf` | Thickness, inside radius, K-factor, layout origin, size and both absolute bend-line X coordinates by component. |
| `cut_list.csv` | Straight `pipe` outputs or explicitly listed tube members | Section, outer dimensions, wall, cut length, quantity, total length, material and component names. |

The Python function `fabricate(model, directory)` expects a freshly built model and a new package directory. The MCP exporter supplies a private staging directory and hashes the completed outputs. Calling the function directly on a directory with existing fabrication files raises an error to avoid overwriting them.

## Enclosure development

This CAD-IR generates both folded parts and their developments.

```json
{
  "name": "VentedCase",
  "parameters": {"width": 142, "depth": 92},
  "features": [{
    "id": "case",
    "op": "mechanical",
    "args": {
      "kind": "sheet_enclosure",
      "params": {"width": "=width", "depth": "=depth", "height": 57, "radius": 3, "thickness": 2}
    }
  }],
  "manufacturing": {"sheet_k_factor": 0.42},
  "exports": ["step", "dxf"]
}
```

Each cover and tray is a two-bend U-channel with constant thickness. The two 90° allowances are each π(r + Kt)/2 using the inside radius r and thickness t. The K-factor defaults to 0.42 and must be strictly between 0 and 1. It is an assumed neutral-axis position. Calibrate it for the chosen material and forming process.

The exporter projects the six paired semicircular ends from a planar face of the folded cover onto the unbent web. DXF closed polylines retain circular arcs as bulges. It checks the rectangular blank area minus openings at K = 0.5 against actual solid volume divided by thickness. This catches mismatched CAD-IR dimensions. The drawing is laid out along X with 10 mm gaps. Each lower edge is at Y = 0. Bend lines are references, separate from through cuts. Manufacturing allowances for kerf, springback, tool clearance and nesting remain process-specific.

Use named `assembly` and `instance` operations to retain individual identities. Rigid transforms applied directly to one enclosure are also supported. The exporter follows the original enclosure parameters and stops at topology edits. Arbitrary solids, boolean-modified cases, hems, compound bends and deeply merged assemblies do not qualify for automatic development.

## Bore recognition

The exporter visits analytic cylindrical faces of solids only. A candidate must span a full revolution, have two complete circular rim edges and a seam, and have surface area consistent with the radius and axial length. The face normal must point toward the axis. This excludes exterior bosses, cylindrical stock exteriors, partial side notches, slot ends and bend radii.

Endpoints are sorted lexicographically so the output does not depend on the sign of the kernel's cylinder axis. Each step in a counterbore has its own row. Blind and through cylindrical portions can both appear. The table describes geometry, including existing tube bores and internal cylindrical cavities. It cannot infer drill access, entry side, thread callouts or toolpaths. Intersecting drillings, split periodic faces, tapers, threads, helical faces and non-analytic approximations may have no qualifying cylindrical segment.

## Straight tube weldment

This example creates reusable rectangular hollow sections with square butt joints. The generated plan consists of ordinary box, cut, translation, instance and assembly features. It can be saved and sent through the same CAD-IR workflow.

```python
from pathlib import Path
from opencad.engine import build
from opencad.fabrication import rectangular_frame
from opencad.manufacture import package

plan = rectangular_frame(width=600, height=400, side=30, depth=20, wall=2)
model = build(plan)
manifest = package(model, Path("frame-output"))
```

The default frame uses two full-height 400 mm posts and two 540 mm rails between them. The 30 × 20 mm profile has a 2 mm wall. Total nominal stock is 1,880 mm. The model assumes sharp section corners, a zero fit-up gap and square ends. Weld beads, miter cuts, available stock lengths and saw kerf are outside this calculation.

Round `mechanical` members of kind `pipe` are included automatically. For other straight hollow members, list the final names in `manufacturing.weldment_members`, for example `["frame.left", "frame.right", "frame.lower", "frame.upper"]`. Explicit names must exist and be unique. Each member must be a single solid with square, parallel annular ends, constant section and concentric profiles. Rectangular tubes need straight flats of equal wall thickness. Unsupported sections and drilled or trimmed members fail validation. The cut list groups equal dimensions and length, using the plan's material. Round stock uses the outside diameter in `outer_mm`. Rectangular stock uses its larger side in `outer_mm` and the other in `secondary_mm`.

Run `python -m pytest -q tests/test_fabrication.py` to verify exported DXF arcs and dimensions, folded-volume conservation, transformed blind and stepped bores, exclusions, tube grouping, frame rebuilding, package integration and invalid requests.
