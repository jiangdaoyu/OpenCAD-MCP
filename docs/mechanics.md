# Mechanical components and kinematics

Use the `mechanical` operation without input features. For selected nominal hardware dimensions, paired components and procurement output see [metric joint sets](fasteners.md). A CAD-IR feature for a reducer can be written as follows.

```json
{
  "id": "reducer",
  "op": "mechanical",
  "args": {
    "kind": "planetary",
    "params": {"module": 1.5, "sun": 18, "planet": 18, "planets": 3, "width": 10, "angle": 42}
  }
}
```

The geometry and motion can also be queried directly.

```python
from opencad.mechanics import build, catalog, kinematics

print(catalog()["engine"])
parts = build("engine", {"cylinders": 4, "angle": 42})
print(parts["piston_0"].Volume())
print(kinematics("engine", {"angle": 42})["points"]["wrist_0"])
```

- All lengths are in millimetres and angles in degrees. Counts must be integral. Each entry in `catalog()` exposes numeric `defaults`, a `description`, `representation`, one default dimensional `check` with an absolute tolerance, and a `variant` override for rebuild testing. That check applies only to the default parameters.
- `build(kind, params)` returns one named OCCT solid per component in assembly coordinates. A single part is called `body`. Multi-part names identify functional roles and use zero-based indices for repeated items. Parameter changes rerun the generator. Keep the CAD-IR to retain design intent.
- `kinematics(kind, params)` returns input degrees of freedom (`dof`), `points` in mm and `angles` in degrees for moving mechanisms, or an empty object for static designs. Use these values for successfully built parameter sets. A motion sample describes the local mechanism before any CAD-IR instance transforms. It has no forces or contact dynamics.
- `geometric` models explicitly represent the described shape. `simplified` models omit internal or manufacturing details identified below. Both produce B-Reps. No generator uses decorative threads, normal maps, mesh teeth or a visual stand-in for a bearing ball.

## Geometry and limits

| Kind | Construction and assumptions |
| --- | --- |
| `flange`, `washer`, `pipe`, `bushing`, `seal` | Flat drilled flange with `pcd` as the bolt-circle diameter, flat washer, straight pipe, plain bearing sleeve and circular-section O-ring in its free state. |
| `shaft`, `key`, `spline`, `coupling` | Central collar with equal journals, round-ended parallel key, external straight spline with flat crests and a rigid sleeve with two radial pilot holes. Spline diameter is across crest flats. No spline fit or threaded set screws. |
| `cam`, `link`, `spring` | Offset disc, slotted-outline two-eye link, open helical spring swept normal to the centreline. Spring diameter follows the wire centre and axial height includes the wire at each end. |
| `ball_bearing` | Two toroidal raceways and free spherical balls. Groove tube radius is 1.01 times ball radius. No preload, cage, seals, or bearing life calculation. |
| `bolt`, `nut` | Explicit helical thread. The modelled basic form and clearance are documented below. |
| `spur_gear`, `helical_gear`, `planetary` | Involute flanks interpolated with B-splines, circular lands and radial root extension where necessary. No cutter-generated trochoid, shift, tip relief or wear correction. |
| `motor_housing`, `gearbox_housing` | Finned sleeve with flanges and axial holes, or two-shaft rounded reducer housing with lid and pilot holes. The reducer ports have no seals or bearing seats. |
| `sheet_enclosure` | Crossed U-channels with tangent inside bends, corner clearances and six cut vents. `sheet_blanks(**params, k=0.42)` gives the rectangular blank envelope and bend centres for each channel along its local length. The [fabrication export](fabrication.md) includes the vent contours on its DXF cutting layer. Each 90° bend adds π(r + kt)/2 along the neutral axis. The default K-factor is an assumption to be calibrated against forming data. |
| `slider_crank`, `engine` | Crank throws and guides with pistons, recessed crowns for rings, rods and hollow wrist pins. The inline short block adds bores, liners, rings, main bearing webs and plain bearings. No cylinder head, valve train, lubrication circuit or combustion simulation. |
| `robot_leg`, `robot_arm` | Two-joint sagittal quadruped leg with a foot pad, or six-axis serial arm with a wrist and drilled flange. Linkages and shaft envelopes only. Drives, cabling, hard stops and load limits are omitted. |
| `centrifugal_pump` | Curved open impeller, shaft, annular collector, tangential outlet and inlet cover. No spiral volute optimisation, seals or hydraulic performance model. |
| `roller_conveyor` | Hand crank, hollow rollers, flanged plain bearings, alternating open belts, frame and moving work pallet. Prescribed rolling motion with simplified fasteners. |

### Roller conveyor

The [Level 5 fixture](../bench/cases/L5_roller_conveyor.json) has ten equally spaced driven rollers. Each station has a tube, two plugs, a through shaft, two flanged bearing sleeves, two pulleys, a thrust ring, a spacer, two washers, a nut and a collar. Adjacent stations are linked by nine separate belts. Six feet and posts, three crossbars, two rails, the crank assembly and a pallet bring the total to **170 solids**. Prototype geometry is shared across stations. Each component retains a separate identity and placement.

| Input | Default | Meaning and accepted range |
| --- | ---: | --- |
| `rollers` | 10 | Integral count from 6 to 20 |
| `pitch` | 64 | Axle spacing in mm, from twice the radius plus 6 mm to 140 mm |
| `width` | 320 | Roller face width in mm, from 160 to 950 |
| `radius` | 24 | Roller outside radius in mm, from 22 to 36 |
| `height` | 160 | Axle height in mm, from 115 to 550 |
| `angle` | 0 | Crank rotation in degrees. Travel must keep the entire pallet between the first and last axle planes. |

The Y-axis is parallel to the shafts. Viewed from −Y, positive crank rotation is clockwise and advances the pallet along +X. Each pulley pair transmits 1 to 1 without slip. Belts alternate between the inner and outer lanes of successive stations. Their 2 mm thick by 6 mm wide sections wrap 17 mm radius pulleys. Each neutral path has length `2 × pitch + 2π × 18` mm. At crank angle θ in radians the pallet has advanced `radius × θ` mm from the centred position, so the reference change to 130° advances it by 54.45427 mm.

Run `python scripts/bench.py L5_roller_conveyor` to check both poses. The independent checks recover shaft and roller centres, sleeve clearance, pulley phase from an eccentric hole in every wheel, belt paths from their solid volume, belt contact, crank pose and loaded pallet position. A shared surface between assembled components may give zero minimum distance. Positive intersection volume is checked separately. A regression test also changes the roller count, spacing, frame size and direction of travel.

This benchmark assumes rigid coupling of the shafts, plugs and pulleys. Belt shapes model the occupied space without tracking material points or tension. Nuts have smooth envelope bores and the model omits shaft threads, keys, welds, drive losses, guards and load ratings. Motion checks concern the specified poses and do not certify the mechanism for fabrication or operation.

### Tooth geometry

Both external gear generators take **transverse** module `m` and pressure angle `α`. Pitch radius is `R = mz/2`, base radius is `Rb = R cos α`, and external root and tip are at `R − 1.25m` and `R + m`. The angular half-thickness on a circle of radius `r ≥ Rb` is

```text
π/(2z) + inv(α) − inv(acos(Rb/r)) − backlash/(2R)
inv(a) = tan(a) − a
```

Angles in the equations are radians. The backlash input reduces each tooth's pitch-circle thickness by the specified length. It applies to each gear individually. The generator interpolates 25 points per flank uniformly in the roll parameter. The signed end rotation for helical teeth is `width tan(helix) / R`. The section is swept by OCCT, so the curved surfaces are approximations to the mathematical involute helicoid. Permitted counts from 12 to 120 still require an independent undercut and manufacturing assessment.

The fixed ring stage uses `r = s + 2p` teeth and requires `(r+s)/planets` to be integral. Planet tip circles must clear one another. The internal spaces are generated with a widened involute cutter profile. Its tip clearance is 0.25 modules. For sun input θ, the carrier turns through `sθ/(r+s)`. Each planet is indexed at its own orbit angle so the two meshes agree. The default set has a 4 to 1 reduction. Input angle 42° gives carrier angle 10.5°. A clearance between surfaces is intentional. This is a rigid prescribed motion with no contact or backlash take-up simulation.

For geometry references see [Jönköping University, spur gears](https://mechanics.ju.se/MachineElements/spur-gears.html) and [Drivetrain Hub, planetary gears](https://drivetrainhub.com/notebooks/gears/geometry/Chapter%204%20-%20Planetary%20Gears.html).

### Thread geometry

A right-handed, single-start, 60° thread with pitch P has a crest flat P/8, root flat P/4 and radial depth `5√3 P/16`. Ruled faces between helical edges form a solid rib. The rib overlaps its core, then both ends are trimmed at the specified axial limits. The bolt runs from −head to +length along Z. A matching nut at Z = 0 has the same thread phase and 0.04P radial clearance. Axially translating a nut by P corresponds to one full turn.

The model uses flat truncations, square ends and no runout or under-head fillet. It does not certify a thread class, root radius, tool allowance or interchangeability. A pitch of at least 0.2 mm and at most one-third of diameter is required. The male tool is limited to 40 turns including the two extra turns used for the through nut. As protection against empty or truncated boolean results, the generator checks that volume agrees within 0.1% with the integrated section. With root radius A and crest radius B the nominal area is `π[A²/4 + B²/8 + 5(A²+AB+B²)/24]`.

## Motion checks and accuracy

The slider moves on +Y while the crankshaft rotates about Z. For a pin at (x,y) the wrist lies at `(0, y + √(rod² − x²))` in the same plane. The four-cylinder default pairs the two outer throws and the two inner throws, 180° apart. The leg angles turn from −Y in the XY plane, with shank orientation equal to hip minus knee. The serial arm rotates about local axes Z, Y, Y, Z, Y, Z in order. Its zero joint pose has a tool centre at (0,0,397) mm for the default lengths. Joint ranges bound the workspace, and a collision check is needed at each requested pose.

Run `python -m pytest -q tests/test_mechanics.py` inside the development environment. Tests cover default and modified builds, positive volume, topology, component identity and pairwise solid intersections. The 25 crank and planetary motion samples cover a revolution in 15° increments. Only explicitly built poses undergo B-Rep interference checks. No continuous path clearance is inferred.

The following values were sampled on macOS ARM64, Python 3.13, CadQuery 2.8.0. They measure kernel geometry against the stated mathematical model before export. They do not bound untested parameters, exchange-format conversion or physical production error.

| Default test | Measurement | Regression criterion |
| --- | --- | --- |
| 24-tooth spur gear, module 2 | Maximum circumferential deviation about 1.55 × 10⁻⁷ mm over 2,304 flank sample points | Below 10⁻⁵ mm at every sample |
| Signed 20° helical gear | 48 tip vertices at each end, theoretical rotation about ±8.69° | Angular mismatch below 0.001° |
| Ø8 mm, P = 1.25 mm bolt | Maximum radial error about 3.68 × 10⁻⁷ mm at 45 intersections over five angular directions | Below 10⁻⁵ mm at every sample and area within 10⁻⁵ relative |
| Corresponding nut | Maximum radial error about 6.14 × 10⁻⁷ mm at 45 intersections | Same radial and area thresholds as bolt |
| Default stage at 0° | Sun/planet and ring/planet surface gaps both about 0.04933 mm for the first planet | No overlap exceeding 10⁻⁷ mm³ at 0° or 42° |

## Reuse review

| Candidate | Evidence and decision |
| --- | --- |
| [cq_gears](https://github.com/meadiode/cq_gears) | Apache-2.0. Includes spur, ring and planetary designs. The project describes itself as work in progress. Use its scope as a comparison. Keep the analytic section and testable indexing local. |
| [cq_warehouse](https://github.com/gumyr/cq_warehouse) | Apache-2.0. Its [documentation](https://cq-warehouse.readthedocs.io/en/latest/) covers dimensional fastener families, bearings and extensions to CadQuery. A candidate for a future standards adapter after separate dimensional data review. |
| [bd_warehouse](https://github.com/build123d/bd_warehouse) | Apache-2.0. A build123d library. Adding a second high-level CAD dependency solely for part generation would broaden the installation and validation matrix. |
| [CadQuery](https://cadquery.readthedocs.io/en/latest/classreference.html) | Reuse the installed kernel bindings through solid, edge, wire, location and workplane APIs. No source or dimensional tables from the three external part libraries are bundled. |

The review is based on project documentation and repository licence declarations. It includes no runtime reliability comparison of those external catalogues.
