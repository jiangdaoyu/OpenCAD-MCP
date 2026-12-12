# Rigid assembly mates in CAD-IR 1.1

[Four-bar example](../examples/four_bar.json) · [Reproducible MCP workflow](../scripts/mcp_linkage.py) · [Analytic geometry checks](../scripts/bench_checks.py)

Run `opencad build examples/four_bar.json` for STEP, BREP, a browser model and four PNG projections. Run `python scripts/mcp_linkage.py --output artifacts/linkage` with a fresh folder to drive the entire mechanism through the MCP SDK. It starts with an undersized link, searches the allowed span, checks the proposal, commits it and measures five positions. It verifies the returned images against the manifest, edits the input angle and exports a viewer with the original pose as an overlay. The command reports its viewer path. The sibling `roundtrip.json` records all requests, results and image counts. This scripted client needs no language model or network access.

## Degrees of freedom

Give the plan `"version":"1.1"` and define `mates` alongside the existing ordered features and joints. Each anchor names a final output component such as `unit.pin`. All bodies use a common right-handed rest frame. Selectors resolve on those rest shapes once per build, before any joint is applied. Joint coordinates are prescribed for a given build. An explicit joint with no parent connects a body to the world. An unconnected root that participates in mates can move and rotate, together with all of its joint descendants. Other outputs remain at their original or joint-prescribed poses. Each mate network must have a path to the world.

The solver applies the joint chain first, solves the remaining rigid transformations simultaneously and adds the plan origin last. A loop belongs in the mate network. A cycle in joint parentage is invalid. An illustrative concentric constraint between two through holes follows.

```json
{
  "id":"drivenPin",
  "kind":"concentric",
  "a":{"component":"crank","selector":{"geometry":"CYLINDER","near":["=throw",0,5]}},
  "b":{"component":"coupler","selector":{"geometry":"CYLINDER","near":[12,16,9]}},
  "tolerance_mm":0.001,
  "tolerance_deg":0.001
}
```

Choose `entity` from face (default), edge, vertex or datum. A geometric selector must return exactly one subshape. Planar faces supply a centroid and oriented normal. A cylindrical face supplies its axis and the centroid projected onto that axis. A circular edge uses the centre and normal of its supporting circle. A line uses its midpoint and tangent. A vertex supplies only a point. Explicit datums take a named point or three coordinates, optionally a nonzero direction. For example, `{"component":"base","entity":"datum","point":"hinge","direction":[0,0,1]}` uses the plan's named datum in the rest frame of the base. Unsupported analytic types require an explicit design datum.

| Kind | Condition imposed | Regular scalar conditions |
|---|---|---:|
| coincident | Points constrained together | 3 |
| distance | Point separation equals positive value in mm | 1 |
| on_plane | Point B lies a signed distance from plane A along A's normal | 1 |
| on_axis | Point B lies on axis A | 2 |
| plane | Parallel normals and signed distance from plane A to point B | 3 |
| concentric | Same infinite axis, free slide and twist | 4 |
| parallel | Aligned or opposed directions | 2 |
| perpendicular | Orthogonal directions | 1 |
| angle | Unsigned angle in degrees strictly between 0 and 180 | 1 |

The signed offset defaults to zero. Use `alignment` for plane, concentric or parallel. Values are `same`, `opposite`, or `nearest` (default, determined from the joint-positioned seed, ties resolve to same). The residual tolerances default to 1e-5 mm and 1e-5 degrees. Select them for the design and check residuals after changes. They describe numerical fit, independently of physical tolerances.

## Inspecting a solution

- `joint_dof` counts prescribed revolute and prismatic inputs. `mate_solution.dof` counts remaining infinitesimal degrees of freedom among participating passive groups with those inputs held fixed.
- The solver uses scaled translations and rotation vectors. It minimizes residuals divided by the specified tolerances and retries a stalled solution from a deterministic perturbation. It independently evaluates final distances and angles before moving the OCCT bodies. A failed tolerance prevents committing the model. Failure to converge does not prove infeasibility.
- `rank` is the numerical rank of the local dimensionless Jacobian evaluated using centred finite differences around the solution. `redundant` is the nominal scalar condition count minus that rank. `transforms` maps rest coordinates to world coordinates as `R p + t`, with a row-major rotation matrix and translation in mm. `residuals` reports each mate by ID. The full solution is available from inspection, verification and every motion frame.
- The example has one driven crank, two passive groups, rank 12 and zero remaining degrees of freedom. Three concentric mates repeat six angular conditions already imposed by the two plane mates. The test measures actual bore rims against a parallelogram with endpoints at (r cos θ, r sin θ) and (L + r cos θ, r sin θ). It also measures thickness and checks component overlaps.
- A consistent underconstrained design is returned with its remaining freedom. The solver is local, with at most 128 mates and 24 passive groups. Each frame starts from its own rest pose. Singularities, other assembly branches, unsampled interference and stability under load require further analysis. Neither the FreeCAD editable subset nor the experimental SOLIDWORKS translator accepts these mates. Neutral shape exports capture a solved position. Keep the plan for editing.
