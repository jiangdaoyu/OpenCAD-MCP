# Changelog

## 0.1.0a4 · Cross-platform preview

- Isolated STL and 3MF tessellation from the source geometry. Measurements and engineering drawings use B-Rep bounds even when a caller has already cached a display mesh.
- Added an optional inspection CSV. It remeasures declared checks on the placed geometry, preserves source expressions and records tolerances, units and signed deviations.
- Linked the offline viewer's inspection results to component isolation and selection. The panel distinguishes missing measurements from a failed check.
- Unified the CAD-IR, MCP and CLI export format lists. Capability discovery now reports the formats available on this host.
- Included dimensional inspection in the MCP mechanism example and clean wheel tests. The three-host comparison now produces an Actions summary with test counts, timings and geometric spreads.

## 0.1.0a3 · Local preview

- Added DXF section import with signed arcs, explicit units, topology checks and analytic area validation. Added calibrated plate image fitting, conflict rejection and an MCP reconstruction demonstration.
- Added nominal metric fastener assemblies, material-aware procurement schedules and a two-plate example.
- Extended the experimental SOLIDWORKS translator with three-point arcs and solid revolutions. Desktop checks remain gated by authorization.
- Added host-specific evidence collection and cross-platform comparison to the release workflow.

## 0.1.0a2 · Local preview

- Added CAD-IR 1.1 assembly mates and per-component materials. Preserved the serialized form of existing 1.0 plans.
- Added a four-bar mechanism, a 170-solid roller conveyor, a reproducible MCP client, bounded dimensional repair and multiple edge treatment proposals.
- Added scaled SVG drawing views, section hatching, detail dimensions, tolerances and a limited flatness callout. Improved edge integration, shared-face selection, small feature sampling and image calibration.
- Added native revisions for eligible service-generated parts with offline protocol tests. Licensed desktop acceptance remains outstanding.
- Bound the full benchmark case and changed plan to every archive. Added world-frame checks during STEP and BREP exchange and FreeCAD readback.

## 0.1.0a1 · Local preview

- Added CAD-IR 1.0, versioned local projects, expressions, point constraints and semantic geometric selection.
- Added CadQuery/OCP modeling, 26 mechanical generators, assembly motion, local metrology, exchange, reference drawings and bounded fabrication operations.
- Added the MCP stdio and authenticated loopback HTTP services, offline Three.js viewer and CPU-rendered multiview feedback.
- Added an experimental Windows COM process and authenticated private bridge. Added optional FreeCADCmd export. FreeCADCmd save, parameter edit and reload passed on macOS arm64. SOLIDWORKS still requires live validation.
- Added five levels of CAD-Bench cases, change detection, analytic checks, readback and cross-platform CI configuration.
