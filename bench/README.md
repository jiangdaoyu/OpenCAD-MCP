# CAD-Bench

This suite tests parametric geometry, mechanical relationships and exchange on a fixed set of reference designs. Each [case](cases) includes requirements, parameters, an editable plan, a tolerance and a prescribed parameter change. Read the [generator assumptions](../docs/mechanics.md) with each design. The models are engineering test fixtures. The engine case is a four-cylinder short block, the pump has an open impeller, and the planetary stage represents one reduction stage. They are unsuitable for production sign-off.

## Reproduce

Run the following commands from the project root with the installed environment active.

```sh
python scripts/bench.py
python scripts/bench.py L3_planetary --output artifacts/review
python -m pytest -q tests/test_bench_checks.py tests/test_mechanics.py
```

The default run starts one process per design in sequence. Results go to `artifacts/bench/<case>`. Existing case directories are refused. Use a fresh `--output` directory for a new review. Successful runs write `run.sha256.json` last, covering all 14 other files including the frozen design. The collector `python scripts/archive_bench.py artifacts/bench` validates the case, changed plan, checks, component list, motion, collisions and exchange records before replacing any reference ZIP. Run the FreeCAD check again whenever these ZIPs change. A nonzero exit, missing evidence or `passed=false` is a failed run. The shared driver reads the frozen case directly. The plans can also be opened with `opencad build bench/cases/L5_engine.json`.

Each ZIP below contains the case, both plans and reports, native BREP, STEP, BOM, four 1920 × 1440 PNGs, a file manifest and numerical evidence. Verify from the reference directory with `shasum -a 256 -c SHA256SUMS` or an equivalent SHA-256 utility. The [measurement log](reference/measurements.json) contains detailed targets, units, tolerances, per-stage times and interference results. Timestamps and CPU timings vary by run.

## Recorded results

On 2026-12-13, macOS arm64, CPython 3.13.18, CadQuery 2.8.0 and cadquery-ocp 7.9.3.1.1, all 15 original builds and 15 changed builds passed. There were 259 solids across the base cases and 156 independent measurements across both builds. No component-pair overlap above 1e-7 mm³ was reported in the sampled configurations. Static contact can still give zero clearance. No SOLIDWORKS results were supplied. `solidworks_comparison` remains null.

| Plan | Solids | Independent checks | Primary span error, mm | STEP relative volume error | Elapsed s | Evidence |
|---|---:|---:|---:|---:|---:|---|
| [L1_flange](cases/L1_flange.json) | 1 | 6 | 0 | 3.3e-16 | 1.82 | [ZIP](reference/L1_flange.zip) |
| [L2_ball_bearing](cases/L2_ball_bearing.json) | 11 | 8 | 0 | 6.5e-14 | 3.74 | [ZIP](reference/L2_ball_bearing.zip) |
| [L2_bolt](cases/L2_bolt.json) | 1 | 4 | 1e-07 | 3.02e-08 | 5.29 | [ZIP](reference/L2_bolt.zip) |
| [L2_helical_gear](cases/L2_helical_gear.json) | 1 | 8 | 2e-07 | 2.23e-13 | 4.17 | [ZIP](reference/L2_helical_gear.zip) |
| [L2_motor_housing](cases/L2_motor_housing.json) | 1 | 8 | 0 | 1.28e-12 | 1.97 | [ZIP](reference/L2_motor_housing.zip) |
| [L2_spur_gear](cases/L2_spur_gear.json) | 1 | 10 | 2e-07 | 1.84e-13 | 2.84 | [ZIP](reference/L2_spur_gear.zip) |
| [L3_four_bar](cases/L3_four_bar.json) | 4 | 24 | 0 | 1.19e-16 | 2.96 | [ZIP](reference/L3_four_bar.zip) |
| [L3_planetary](cases/L3_planetary.json) | 9 | 12 | 2e-07 | 1.33e-12 | 44.01 | [ZIP](reference/L3_planetary.zip) |
| [L3_sheet_enclosure](cases/L3_sheet_enclosure.json) | 2 | 4 | 0 | 1.09e-14 | 2.68 | [ZIP](reference/L3_sheet_enclosure.zip) |
| [L3_slider_crank](cases/L3_slider_crank.json) | 5 | 6 | 0 | 2.57e-14 | 2.72 | [ZIP](reference/L3_slider_crank.zip) |
| [L4_centrifugal_pump](cases/L4_centrifugal_pump.json) | 4 | 4 | 0 | 1.38e-10 | 3.71 | [ZIP](reference/L4_centrifugal_pump.zip) |
| [L4_robot_arm](cases/L4_robot_arm.json) | 10 | 8 | 0 | 1.58e-15 | 3.39 | [ZIP](reference/L4_robot_arm.zip) |
| [L4_robot_leg](cases/L4_robot_leg.json) | 8 | 6 | 0 | 1.4e-13 | 2.32 | [ZIP](reference/L4_robot_leg.zip) |
| [L5_engine](cases/L5_engine.json) | 31 | 24 | 0 | 7.89e-15 | 9.32 | [ZIP](reference/L5_engine.zip) |
| [L5_roller_conveyor](cases/L5_roller_conveyor.json) | 170 | 24 | 0 | 2e-16 | 33.79 | [ZIP](reference/L5_roller_conveyor.zip) |

## FreeCAD exchange check

All 15 reference STEP files were additionally opened with FreeCADCmd 26.3.0 on macOS arm64. The [external readback log](reference/freecad.json) compares solid counts, validity, volume, world bounds and volume-weighted centre against the original report. The largest observed absolute bound error was 2.42 × 10⁻¹¹ mm. The maximum centre displacement was 0.00166 mm. Each row identifies the source ZIP by its SHA-256 digest. Run `python scripts/freecad_readback.py` with `OPENCAD_FREECAD_CMD` set to an installed, trusted executable. FreeCAD and CadQuery both use OCCT, so this check covers another application and import path. The SOLIDWORKS comparison is still pending.

## What the numbers mean

- The primary error is the absolute deviation of one declared span. The four-bar fixture checks both the complete vertical stack and the horizontal coupler span. Each plan defines its own allowed deviation. The separate [measurement code](../scripts/bench_checks.py) tests the initial and changed shapes against design equations, including pitch-circle spacing, screw profiles, gear flanks, arm and crank geometry, and impeller vane positions. The changed library designs omit the original fixed span check and rely on the independent changed-design checks. Both four-bar builds keep their span checks. The negative controls submit old geometry in place of each changed build and require rejection.
- Motion is verified at discrete configurations. Vertex and edge-midpoint sets are compared independently of topological ordering. A balanced impeller can turn without changing its centroid or volume. A preliminary run exposed this weakness in the former scalar-only change detector. The current checks use the landmarks along with design-specific tests. Landmark distance is a sampled point-set metric, not material travel.
- Time includes building, changing the plan, exact pair tests, export, rendering and STEP/BREP readback, excluding interpreter startup. Reimport must preserve valid topology and the number of solids. The maximum absolute coordinate error of the world bounding box and the Euclidean displacement of the volume centre must each stay within that design’s primary span tolerance. These tests can miss compensating errors in individual parts. The relative volume limit is 1e-4 for helical, threaded and curved-impeller cases and 1e-5 for the other cases. Those limits address exchange regression, distinct from manufacturing tolerances. OCCT adaptive integration reduces sensitivity to parameterization of curved faces. Error values measure consistency within this kernel.
- The [four-bar linkage](../docs/mates.md) uses a local mate solve. Both poses must have rank 12 with no free passive motion. Its 24 independent checks include direct upper bore positions, rim counts and thickness. The other designs use analytic positioning. Sketch DOF and rank are exercised separately. The suite does not establish reliability beyond the listed parameter changes, all poses, materials, fatigue, stress, thermal behavior or flow performance.
