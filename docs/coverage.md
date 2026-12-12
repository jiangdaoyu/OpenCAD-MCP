# Capability and acceptance matrix

The independent engine runs in the [three-platform CI workflow](https://github.com/jiangdaoyu/OpenCAD-MCP/actions/workflows/ci.yml). Local WebKit and FreeCAD evidence comes from one macOS arm64 machine. “Adapter” means code and offline tests exist, with no live acceptance. “Excluded” means the request is unsupported or requires an external step. See [bench results](../bench/README.md) and [platform gates](#platform-gates).

| Capability | Independent engine | Windows adapter | Evidence or boundary |
|---|---|---|---|
| Parametric editing | CAD-IR replay, SQLite revisions, copy, undo, snapshot, restore, optimistic writes | Regenerate feature nodes and numeric globals. [Revise](native.md#native-revisions) selected dimensions and configurations on copies of service-generated parts | Pipeline tests. No arbitrary existing document edits |
| Sketch | Lines, arcs, circles, ellipses, rectangles, polygons, splines, projection and point constraints | XY lines, three-point arcs, polygons, ellipses, circles and rectangles | Geometry tests and native compilation tests. Solver covers point relations and fixed-radius line tangency |
| Solid creation | Primitives, booleans, extrude, revolve, loft, auxiliary guide, sweep, shell, ribs, draft, fillets, chamfers, patterns, mirror and split | Box, cylinder, translated instances, blind extrusion, [coplanar solid revolutions](native.md#arc-profiles-and-revolutions) and booleans | Geometry tests. Invalid or ambiguous selectors fail |
| Surface creation | Spline fit, NURBS conversion, ruled, UV trim, simple offset, sewing, thickening, solidification | Uncapped surface extrusion option | General patch networks and arbitrary trimming loops excluded |
| Mechanical components | 28 [generators](mechanics.md), including explicit helical threads and involute gear flanks and [metric fastener sets](fasteners.md) | No automatic library translation | Mechanics tests sample actual sections. Some mechanisms are simplified |
| Assembly | Nested groups, instances, fixed, prismatic and revolute joints, limits, [nine mate types](mates.md), passive closed-chain motion and collision samples | Fixed, flattened assembly with saved part files | Four-bar analytic checks. Local solutions at discrete poses. No continuous collision or dynamic load analysis |
| Verification | Exact-shape validity and bounds, volume and area integration, center, inertia, [component materials and mass properties](materials.md), analytic diameter, local curvature/chord and pairwise separation | Reopened body extents and properties, metric checks | Local probes do not certify global minimum wall thickness. Local face checks rejected on Windows |
| Visualization | Offline interactive WebGL, topology information, clip, hide, explode, overlay, measurements, four CPU-rendered PNGs | Named views, appearance and BMP | Python and opt-in WebKit tests. Mesh picks are approximate |
| Manufacturing | [Dimensioned SVG drawings](drawing.md), hatched section, detail view, top-face flatness callout, DXF sections, supported sheet developments, hole tables, BOM, [dimensional inspection](inspection.md), fastener schedules and tube cut lists | Native drawing views, sheet base and weldment container options | [Scope](fabrication.md). Full GD&T, shop-ready drawing automation and standards certification excluded |
| File output | STEP, IGES, BREP, STL, 3MF, SVG, DXF, JSON, CSV, HTML, PNG | SLDPRT, SLDASM, SLDDRW, STEP, BMP | [FCStd](freecad.md) adapter separately gated. Mesh formats lose exact surface semantics |
| Agent workflows | Typed tools, batch features, [plate image estimates](photo.md), [DXF profiles](dxf.md), diagnostics, multi-feature repair, bounded single-parameter adjustment, calibrated image feedback and export | Explicit bridge actions | [Schemas](tools.json). Agent handles general reasoning |
| Engineering analysis | Geometry and a host-side solver contract | Licensed modules excluded | No numerical FEA, heat or fluid solver registered |
| Transport | stdio and local authenticated Streamable HTTP | Loopback or authenticated private IPv4 TLS, serial STA jobs, chunk transfer and audit | SDK clients, simulated HTTPS bridge, timeout, reconnect and cancellation tests |

## Platform gates

| Target | Current state | Evidence required for expanded claims |
|---|---|---|
| macOS arm64 | Local independent engine, CLI, both MCP transports and WebKit run | Repeat in a clean checkout on target hardware before a stable release |
| Linux x86_64 | Ubuntu 24.04 hosted runner | Require Linux qualification and the same-commit comparison |
| Windows x64 | Windows Server 2025 hosted runner, independent engine | Require Windows qualification and the same-commit comparison |
| FreeCADCmd | Native save, edit, recompute and reopen passed on macOS arm64 with conda-forge 26.3 | Run conditional FCStd tests on other target installations |
| Licensed SOLIDWORKS | Adapter and simulated COM contract checks | Run [direct desktop gates](native.md), including template, localization, file references, properties and failure recovery |
| Mac → Windows | Local HTTPS loopback with simulated executor | Run [bridge acceptance](native.md) over the private network and preserve sanitized measured differences |

A missing gate remains unverified even if the corresponding offline tests pass. Default CI does not connect to the user's workstation or a licensed application.
