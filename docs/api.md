# CAD-IR 1.0, 1.1 and MCP API

Use [tool signatures](signatures.md), [MCP input schemas](tools.json) and the [plan schema](cad-ir.schema.json) together. The schema specifies the plan envelope. Operation signatures and geometry are checked by the worker. See [examples](../examples) for ready-to-run files.

## Workflow

1. Read `opencad://library/catalog` and `opencad://ir/schema`. The `design` prompt accepts a requirements string. `capabilities` reports the local kernel, operation signatures, mechanical defaults, optional FreeCAD discovery and the bridge contract. Only the remote capabilities call tests the configured Windows endpoint.
2. Pass text to `analyze_design_requirements`. This is a bounded English/Chinese keyword and named-number extractor. For example, `法兰 外径 80 内径 24 厚度 10` identifies a flange and candidate dimensions. A client with vision should interpret drawing annotations and choose reference points. For a PNG/JPEG, pass raw base64 to `measure_reference`, with `scale_mm=50`, `calibration=[[10,10],[110,10]]` and `measurements={"pitch":[[10,50],[70,50]]}`. The pitch estimate is 30 mm. Pixel coordinates start at the top left. The estimate assumes a common plane and uniform scale. No OCR, perspective correction or inference of hidden dimensions is performed.
3. Call `create_modeling_plan` with a library kind, box or cylinder and a parameter object, or construct a plan directly. The result includes assumptions and unspecified defaults. Review material, units, design intent, clearances, safety factors and numerical checks before execution. Omitted checks cannot establish dimensional compliance.
4. `validate_modeling_plan` constructs real shapes without saving. Read `valid`, `report.checks`, constraint ranks and component properties. `diagnose_model_failure` returns the failed feature and operation for build errors. `repair_model` can halve failing positive literal fillet radii or chamfer lengths, with a total budget of eight edits across the feature graph. It returns a proposal only after the original checks pass. Equations and acceptance conditions are preserved. Review changes before committing.
5. `execute_modeling_plan` creates or appends to a project. Pass `create_only=true` for a new project, `expected_revision` for optimistic concurrency, and a unique `request_id` for retries. It saves the plan and measurements. The result contains `id`, `parent`, `project`, `digest`, `plan`, `report`, `created` and `replayed`. A different plan using the same key fails. A successful call does not yet export files.
6. Inspect the tree and geometry, check assembly interference, render views, verify dimensions and sample motion. Edit parameters with `rebuild` or update the complete plan. Compare revisions. All writes use the same checks before advancing the head.
7. Use `export_manufacturing_package` with optional `formats` and a previous revision ID for an overlay. The result gives a server-local `directory`, `revision`, geometry summary, timing and SHA-256 manifest. `render_multiview` returns that metadata with four PNG image content blocks in front, right, top, isometric order.

### Reference input and parametric hardware

`fit_reference_plate` takes a filled plate image, supplied thickness and either a calibrated top view or a known distance between two pixels. On ambiguity it returns no plan. Review the fit residuals, add independent checks and validate before execution. See [image requirements](photo.md).

`import_dxf_profile` accepts text DXF bytes as base64, selected layers, units and thickness. It returns a measured candidate, exact line and arc sketch, circle parameters and consistency checks. See [DXF reconstruction](dxf.md). Neither tool accepts a filesystem path from an MCP caller.

For a nominal through fastening, `analyze_design_requirements` can extract `metric joint M8x1.25x30 grip=16` or `公制连接件 M8×30 夹紧厚度16`. Use `capabilities.fasteners` to select coarse pitches, lengths and nominal dimensions. `create_modeling_plan` accepts `kind="metric_joint"` with diameter, under-head length and grip in mm. A package with surviving kits includes `hardware.json` and `procurement.csv`. See [fasteners](fasteners.md).

### Bounded dimensional correction

For a plan that already builds but misses a fixed numeric target, pass `adjustment` to `repair_model`. For example, `{"parameter":"span","lower":45,"upper":55,"check_index":1}` varies a single existing literal parameter. The check index is zero-based. The requested interval must bracket a root of the signed measurement error. The search uses Brent’s method with at most 24 iterations. Every trial builds real geometry. Invalid trial geometry, an expression-driven parameter or selected target, a failed solve or an unmet final check rejects the proposal. Other checks with expression targets are reevaluated. The result includes the unchanged checks, trial measurements, assumptions and the verified proposal. Review dependent quantities, material, clearances and motion before saving. See the [stdio example](../scripts/mcp_linkage.py).

## Data contract

The default is version 1.0. Set `"version":"1.1"` for [rigid mates](mates.md) or [per-component material overrides](materials.md). Empty extensions are omitted to preserve existing revision digests. The experimental Windows and FreeCAD translators reject nonempty extensions.

Identifiers start with an ASCII letter, followed by up to 47 letters, digits or underscores. Names are case-sensitive. Project and feature names are independent. Units are mm, mm², mm³, degrees, kg and kg/m³. The global frame is right handed. `origin` translates outputs after joint positioning. `datums` are named local 3D points. Use `datum` in place of an operation's `origin`. Plane names are XY, XZ, YZ or their reversed pairs.

`parameters` maps names to numbers or expressions beginning with `=`. Arithmetic supports names, numeric constants, parentheses, unary signs and + − × ÷ using ASCII operators. Expression values may reference later parameters. Unknown variables, cycles, calls, attributes and nonfinite or out-of-range results fail. Each expression is limited to 192 characters and 80 syntax nodes. Expressions in feature arguments, joint values, acceptance targets, selectors and manufacturing metadata resolve before execution. They are numerical and do not automatically convert units.

Each entry in `features` has `id`, `op`, optional `inputs` and `args`. Inputs must refer to earlier features. List all final feature IDs in `outputs` or the last feature is used. Example plans include [a dimensionally checked plate](../examples/plate.json), [a bridge-compatible boolean](../examples/shared.json) and [a joint](../examples/linkage.json). Plans accept 256 features and 128 outputs. Component names join feature IDs and mechanical subparts with dots.

### Sketches

Each sketch has `entities`. Two-dimensional coordinates may be fixed arrays or names in `points`. The latter are solver variables with initial positions. A minimal constrained circle is shown below.

```json
{
  "name":"boss",
  "parameters":{"r":5,"height":12},
  "features":[
    {"id":"profile","op":"sketch","args":{
      "points":{"c":[1,2]},
      "constraints":[{"kind":"fix","points":["c"],"value":[0,0]}],
      "entities":[{"kind":"circle","center":"c","radius":"=r"}]}},
    {"id":"boss","op":"extrude","inputs":["profile"],"args":{"height":"=height","direction":[0,0,1]}}
  ],
  "checks":[{"metric":"diameter","selector":{"geometry":"CYLINDER"},"target":"=r*2","tolerance":0.01}]
}
```

| Entity kind | Fields |
|---|---|
| line, arc | start and end. Arc also uses mid on the curve |
| circle, ellipse | center and radius, or center plus rx and ry |
| rectangle | lower-left origin, width and height |
| polygon, regular | points, or center with radius and sides |
| spline | points, optional periodic flag |

`constraints` use `kind`, ordered `points` and where relevant `value`. Fix has one point and a coordinate pair. Horizontal, vertical, coincident, concentric, distance, dx, dy and reference take two points. Concentric operates on center points. Distance and signed dx/dy drive a scalar. Reference records a measured distance only. Parallel and perpendicular use two point pairs. Symmetric uses two axis points and the reflected pair. Tangent uses two line points, a circle center and a fixed radius. Curve radii are controlled by expressions. This is a point solver, with no general spline tangency solver.

The report gives fitted points, reference distances, residual, rank, degrees of freedom and redundant equation count. `under` or `redundant` require design review. Conflicts beyond the sketch tolerance fail. Solver rank is local. Constraints cannot distinguish disconnected solution branches by themselves.

### Solids, surfaces and selectors

- Box extends along positive X, Y and Z from zero. Cylinder and cone grow along positive Z. Sphere is centered at zero. Transform with translate, rotate or mirror. Pattern produces a compound with a linear offset or angular step. Use separate instances for component-level interference.
- Extrude, revolve and sweep accept one closed outer profile with optional interior loops. Extrude follows the computed face normal unless a direction is given. Specify direction for winding-independent results. Tapered holes need a separate cut. A rib extrudes and joins a closed cross section. Boolean operation order is target then tool. Split retains all results.
- Loft uses single-wire sections. Guided loft takes a spine, auxiliary rail and two or more single-wire sections. `path` takes 3D points. `project` casts a wire along a specified vector onto one face. `face` extracts a selected face. A grid surface is a spline approximation through a rectangular 3D grid. Use `nurbs` for conversion, `trim` for rectangular parametric bounds [u0,u1,v0,v1], `ruled` between wires, `offset` for simple surface offsets, `sew` for shells, `solidify` for a closed shell and `thicken` for a single face. Kernel feasibility still depends on the geometry.
- Selectors intersect filters for `geometry` such as PLANE, CYLINDER, LINE or CIRCLE, signed planar `normal`, line `parallel`, centroid `extreme` such as +z or -x, and 3D `near` distance. Ties within 1e-7 mm are ambiguous. Use `all:true` only when an operation should act on the entire selected group. Fillet and chamfer select edges. Shell and draft select faces. No stable ordinal references exist.

### Assemblies and verification

`mechanical` takes a kind and a numeric `params` map. See [28 families](mechanics.md). An `assembly` groups inputs, including nested groups. An `instance` rotates a source about an axis and then translates it. A joint constrains one named component to a parent or the world. Input placements are rest poses in the common frame. Revolute and prismatic joints each contribute one driven coordinate. A fixed joint contributes zero. Child transforms apply before parent transforms. Cycles, multiple parents and out-of-range values fail. `sample_motion` accepts 2–60 values for a named parameter. It returns world centers and pairwise collision data at each sample. Library kinematics are reported in the generator's local frame. CAD-IR 1.1 also solves [closed chains using mates](mates.md). A solution includes poses, residuals, numerical rank and remaining freedom at each fixed input. Collision checks apply only to the sampled positions.

`checks` specify a metric, target and absolute tolerance in that metric's unit. Supply a component path to restrict scope. The overall metrics are axis-aligned spans x/y/z, volume, area and mass. Mass requires material density. Local metrics `face_area`, `edge_length`, `diameter` for a cylinder, and `wall_chord` require a selector. `face_distance` also requires `second`. It measures the shortest separation. A chord is local to the sampled face. Supply an explicit UV to `inspect_geometry` if a trimmed region excludes the parameter midpoint.

`inspect_geometry` includes geometry validity, counts, bounds, centers, geometric inertia in mm⁵ and density-scaled inertia in kg·mm². Volume and surface integration use OCCT adaptive quadrature. A global material applies unless a component is given a complete material override. With overrides, `total.center` is the geometric centroid and `total.mass_center` is the density-weighted position when known. Compound properties include overlaps. `check_assembly_interference` computes common solids across component pairs, with a reporting floor of 1e-7 mm³, and minimum surface separation. Touching may give zero separation without overlap. `compare_models` returns differences in scalar totals, second minus first, plus a per-component symmetric nearest-point distance on the sets of B-Rep vertices and edge midpoints. This detects changes such as a balanced rotor turning about its axis. Sampling cannot prove full shape equivalence.

## Persistence, exports and errors

`project_history` returns head, up to 500 revisions and named snapshots. `manage_project` accepts open, copy to a new project named by `name`, snapshot using a new `name`, undo or restore by name or revision. A copy starts a new history. Opening a revision does not change the head. The DXF reader accepts only a constrained contour subset. General native CAD document upload through MCP is disabled.

The `export_formats` field in `capabilities` lists formats available on this host. Use `inspection` for a [dimensional CSV](inspection.md) when the model has declared checks. The file records the CAD measurements, limits and deviations. The [viewer](viewer.md) also shows those values and can isolate the associated component.

A package always includes the plan, report, per-component BOM and manifest. STEP and BREP preserve boundary geometry. IGES uses solid model mode. STL and 3MF tessellate derivatives. `drawing` creates a [scaled vector sheet](drawing.md) with three projections, an XZ section, a local detail, dimension arrows and optional tolerances, bore data and a +Z flatness callout. A missing section can fail the export. `dxf` adds a mid-height section, hole table and supported [developments and cut lists](fabrication.md). A generic U-channel can be specified with `manufacturing.u_channel` using outside width, depth, height, thickness, radius and k_factor. `viewer` creates [offline HTML](viewer.md). `png` creates four images with independent pixel calibration and projection axes in `manifest.views`. Optional [FCStd](freecad.md) and [Windows formats](native.md) have separate translators.

Tools return JSON in structured content and text, plus images where applicable. Worker failures set `isError` and include `error.code`, `message`, `feature` and `operation`. The SDK can reject malformed arguments before the worker starts. Send a progress token for feature and completion notifications. Cancel using MCP cancellation for a local call, or the bridge cancel action for a remote job. The [security model](../SECURITY.md) explains the trust boundary.
