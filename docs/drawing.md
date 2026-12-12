# Engineering drawing export

Request `drawing` in a manufacturing package to write `drawing.svg`. The [bearing mount example](../examples/drawing_mount.json) is a complete CAD-IR plan. It includes two bores on a 60 mm pitch, a 22 mm plate, a full-size A3 drawing and a three-times enlargement of the first bore. Rebuild after changing a design parameter to regenerate the projections, witness lines, cuts and hole data.

```python
from pathlib import Path
from opencad.engine import build
from opencad.ir import Plan
from opencad.manufacture import package

plan = Plan.model_validate_json(Path("examples/drawing_mount.json").read_text(encoding="utf-8"))
package(build(plan), Path("artifacts/bearing_mount"))
```

The vector sheet has physical millimetre dimensions. Print at 100% on the specified landscape paper. Disable page scaling and check the known overall dimension before relying on a print. Fonts come from the local SVG renderer.

## Configuration

Options belong in the `manufacturing.drawing` object. All numeric inputs accept CAD-IR expressions beginning with `=` wherever their resolved type is valid. Use an integer literal for `decimals`. The exporter validates the resolved object and model geometry. Unknown keys and unsupported options raise errors.

| Field | Accepted values | Meaning |
| --- | --- | --- |
| `paper` | `A2`, `A3` (default), `A4` | Landscape 594 × 420, 420 × 297 or 297 × 210 mm |
| `revision` | 1–8 letters, digits, dots, underscores or hyphens | Title block revision, default `A` |
| `scale` | Number from 0.00001 to 1000 | Printed size divided by model size. Use 0.5 for 1:2. Omit for automatic sizing. Explicit scales must fit the frame. |
| `decimals` | Integer from 0 to 5, default 2 | Decimal places in nominal dimensions and the bore table |
| `hidden` | Boolean, default true | Dashed hidden edges on the orthographic and detail views |
| `section_y` | World Y coordinate in mm | Defaults to the midpoint of the model Y range. The plane must pass through solid material. |
| `detail` | `{"center":[18,28],"radius":13.6,"magnification":3}` | World XY centre and circular radius in model mm. Magnification is relative to the main scale, above 1 and at most 100. Defaults to 2 for an explicitly provided detail. |
| `tolerances` | Object of positive symmetric tolerances in mm | Valid keys are `x`, `y`, `z`, `diameter` and `pitch`. Each must be smaller than its nominal size. |
| `gdt` | `{"type":"flatness","surface":"+Z","value":0.03}` | Draws a flatness frame with a leader to the model's single planar face at maximum Z. Ambiguous or missing targets are rejected. |

The detail circle must contain a visible projected edge. If omitted, the exporter picks a complete upper bore when practical, otherwise an actual visible point. The printed enlargement links to the source circle marked B. When a bore is centred in the detail and its entire upper rim fits, its diameter receives a two-arrow dimension. A diameter tolerance requires that match. Supplying `tolerances.pitch` adds centre-to-centre spacing for exactly two qualifying bores at the same Y coordinate.

## What the dimensions represent

- The top, front and right views use third-angle placement with [OCCT hidden-line removal](https://dev.opencascade.org/doc/refman/html/class_h_l_r_b_rep___h_l_r_to_shape.html) and [orthographic projectors](https://dev.opencascade.org/doc/refman/html/class_h_l_r_algo___projector.html). Front looks along +Y. The top view is above front and the right view shares the front view's Z centre. X, Y and Z dimensions use the current B-Rep bounds with extension lines attached to projected contours.
- Section A–A intersects each solid with an XZ plane at the stated Y. Hatching follows the resulting planar faces. Inner loops remove material from the hatch. The drawing reports total cut area, so overlapping assembly solids can count twice. This is a removed cross-section without geometry behind the plane.
- The upper bore table uses [analytic cylinder recognition](fabrication.md). It includes complete Z-axis cylindrical segments ending at the assembly's highest Z. Coordinates are absolute world X and Y values. Length refers to the individual cylindrical segment. Rows are ordered by decreasing Y, then increasing X. The sheet labels up to eight and reports overflow. Request `dxf` for the complete `holes.csv`, including other orientations and levels.
- Printed tolerances and flatness are design annotations. CAD-IR acceptance checks are separate. A passing model verification does not certify a physical surface, GD&T conformance or manufacturing readiness.

The plot samples projected curves for SVG display. Nominal dimensions and section areas come from the CAD model, so use STEP or BREP for geometry exchange. This single-sheet reference drawing does not provide automatic annotation collision resolution for dense assemblies, full ISO or ASME drafting compliance, arbitrary datum frames, hole fits, thread specifications, surface texture or production sign-off. Review the exported sheet at print size. The exporter requires solid geometry and reports unrepresentable requests.

Run `python -m pytest -q tests/test_drawing.py` to check scale, paper sizes, rebuilt dimensions, occluded bore silhouettes, section holes and areas, local enlargement, XML escaping, invalid requests and the flatness target. The initial macOS verification also rasterized the SVG with the system renderer and visually checked the mount, a hollow transverse tube and a plain box.
