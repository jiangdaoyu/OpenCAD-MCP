# Reconstructing a section from a DXF

Use `import_dxf_profile` when a planar engineering drawing contains the exact boundary of a constant-thickness part. It returns an editable plan and measured B-Rep properties without changing a project. Thickness is an independent design input in millimetres. A front elevation or an annotated layout does not uniquely determine a solid.

## Try it locally

```sh
opencad build examples/drawing_mount.json --formats dxf png
# Replace PACKAGE with the directory printed by the build.
opencad profile PACKAGE/section.dxf --thickness-mm 22 --layer 0 > contour.json
opencad validate contour.json
opencad build contour.json --formats step brep viewer png
```

The CLI reads a file selected by the operator. The corresponding MCP call takes `dxf_base64` containing only base64-encoded text DXF bytes, `thickness_mm`, an optional identifier `name`, optional `layers` and optional `units`. Repeat `--layer CUT --layer BORES` on the CLI to include multiple layers. The default uses all model-space entities. Layer names match exactly. Paper-space entities and explicitly excluded layers are counted in `excluded`. Check `selected`, `excluded` and `source_sha256` before accepting the result.

- Supply a UTF-8 or ASCII text drawing. The input limit is three million base64 characters and 160,000 lines. The reader uses bounded group records in the ENTITIES section. It neither resolves external files nor expands blocks. Layer display settings, line weights and plot styles do not define geometry. The caller chooses which layers form the contour.
- Model coordinates follow the [DXF unit header](https://ezdxf.readthedocs.io/en/stable/concepts/units.html). Supported units are mm, cm, m and in. A unitless file requires an explicit choice. Contradictory declarations fail. Thickness always uses mm.
- The profile accepts lines, [circular arcs](https://ezdxf.readthedocs.io/en/stable/dxfentities/arc.html), circles and zero-width [lightweight polylines](https://ezdxf.readthedocs.io/en/stable/dxfentities/lwpolyline.html), including signed bulges. Arcs remain analytic. XY planes with either vertical normal are supported. Coordinates are transformed to world XY. The common source elevation is reported as `elevation_mm` and the new extrusion starts at Z = 0. Unsupported entities on selected layers, nonplanar coordinates, incomplete profiles and ambiguous endpoints fail.
- The current budget is 4,096 raw entity records, 256 selected records, 256 profile segments after polyline expansion and 60 circles. The boundary must be one outer loop enclosing non-intersecting through voids. Separate islands, variable thickness, counterbores, construction lines, annotations and splines are outside this translator's scope. Consider a separate layer for each profile.

## Editing and checking

The plan exposes XY `scale`, `thickness` and each circle's unscaled centre and radius as `c1_x`, `c1_y`, `c1_r`, etc. A scale change multiplies all planar lengths. The original curve points remain in the sketch expressions. The generated `net_area_*` and `area_mm2` equations are reference quantities. If manually changing a non-circular boundary, recompute its reference area independently. Use the design's own tolerances for acceptance.

The reader traverses endpoints in either direction with a 1e-7 mm joining tolerance. It integrates signed chord areas in a local frame and adds circular segment areas. For a signed arc angle θ, that contribution is r²(θ − sin θ)/2. The largest closed loop is the exterior. The engine builds the CAD-IR, checks the resulting solid, compares volume against net area times thickness, and checks extrusion depth and circle diameters. These are consistency checks for conversion. Add independent nominal dimensions, position requirements and material before manufacturing.

## Comparing raster and vector input

Run `python scripts/mcp_reference.py --output artifacts/reference` in an activated environment with a fresh directory. A real stdio client builds the [dimensioned mount](../examples/drawing_mount.json), obtains a 1920-pixel top view and a DXF cross-section, and checks independent image calibration. It deliberately supplies a conflicting scale and requires an ambiguous result. It tests the calibrated [image estimate](photo.md) against the stated tolerances and records the outcome even if rejected. It then verifies the vector reconstruction and saves STEP, BREP, four views and a viewer.

The output `reference.json` contains the checks and the differences in volume, area, spans and centroid. A controlled rendering demonstrates the algorithm's behaviour on that input. It cannot establish camera accuracy, infer hidden geometry or certify a manufactured part.
