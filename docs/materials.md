# Component materials and mass properties

CAD-IR 1.1 supports a uniform material per final component in the independent engine. Use the exact component names from `inspect_geometry` or the exported `report.json`. A component listed in `component_materials` takes its entire material record from that mapping. All other components inherit `material`. In particular, assigning a grade without a density leaves that density unknown. No material database or grade-name lookup is assumed.

## Example

These illustrative densities give two identical blocks different masses. All lengths are in mm, densities in kg/m³ and masses in kg.

```json
{
  "version": "1.1",
  "name": "Fixture",
  "origin": [10, 20, 30],
  "material": {"name": "Light", "density_kg_m3": 1000},
  "component_materials": {
    "pair.copy": {"name": "Heavy", "density_kg_m3": 3000}
  },
  "features": [
    {"id": "base", "op": "box", "args": {"length": 10, "width": 20, "height": 30}},
    {"id": "copy", "op": "instance", "inputs": ["base"], "args": {"offset": [40, -10, 20]}},
    {"id": "pair", "op": "assembly", "inputs": ["base", "copy"]}
  ],
  "checks": [
    {"metric": "mass", "target": 0.024, "tolerance": 1e-9},
    {"component": "pair.copy", "metric": "mass", "target": 0.018, "tolerance": 1e-9}
  ]
}
```

The two output keys are `pair.base` and `pair.copy`. The base weighs 0.006 kg and the copy 0.018 kg. The volume centroid is [35, 25, 55] mm. The center of mass is [45, 22.5, 60] mm. The expected central inertia tensor in kg·mm² is

```text
[ 4.85   1.80  -3.60 ]
[ 1.80  11.00   0.90 ]
[-3.60   0.90   8.65 ]
```

## Reading results

| Field | Meaning when component materials are enabled |
| --- | --- |
| `components.<key>.material` | Effective material name and density after applying replacements |
| `center`, `inertia_mm5` | Geometric centroid and volume inertia about it, independent of material |
| `mass`, `mass_center` | Mass in kg and center of mass in global mm for a component or the assembly |
| `inertia_kg_mm2` | Symmetric 3 × 3 tensor about the corresponding mass center, using global XYZ directions |
| `total.mass_complete` | True when every output component contains solid volume with known density |
| `total.missing_density`, `total.non_solid` | Component names with no density or no solids, respectively |

The engine integrates the placed B-Rep solids, so rotations are already included in the component tensors. For volume in mm³, multiply by density and by 10⁻⁹ to get mass in kg. Multiply each geometric central tensor by the same density conversion, then apply the [parallel-axis theorem](https://ocw.mit.edu/courses/8-09-classical-mechanics-iii-fall-2014/6fe39e8d5ce4ce746ca256dfea665eda_MIT8_09F14_Chapter_2.pdf#page=12) to add the contribution of the component's displacement from the assembly mass center. The off-diagonal shift for different axes i and j is −m rᵢ rⱼ. This uses the central moments provided by [Open CASCADE GProp_GProps](https://dev.opencascade.org/doc/refman/html/class_g_prop___g_props.html).

For solids whose bounding-box center lies more than 100 box diagonals from the origin, integration uses a temporary translated shape to reduce cancellation in the central moments. The centroid is transformed back to the original coordinates. This numerical correction also applies to single-material models.

## Validation and export

- Unknown output keys fail the build. Use full flattened names. A single component containing several solids gets one density. For different densities, keep the bodies as separate outputs.
- When density or solid volume is missing, the three assembly mass-property fields are null. Known individual results remain available. An acceptance check for an unavailable mass fails explicitly. Density is a positive finite number up to 100,000 kg/m³. These mass estimates exclude coatings, manufacturing variation and unmodeled material.
- Component volumes are added even when geometry overlaps. Run `check_assembly_interference` before relying on assembly mass. Sheets or wires alone have no volumetric mass model.
- The manufacturing package stores effective material names and masses in `bom.csv`. Unknown mass is blank. The weldment `cut_list.csv` groups by grade name, density, section and cut length. Identical sections with different grades or inconsistent density records stay separate. Check `report.json` for the density of each listed component.
- Keep the plan and report with neutral CAD files. Component material data is not guaranteed to survive a neutral-format exchange. The current FCStd and native SOLIDWORKS adapters explicitly reject nonempty overrides.
- CAD-IR 1.0 rejects nonempty overrides. An empty mapping is omitted during serialization. The legacy report shape remains unchanged when no overrides are supplied.

The analytic checks in [test_materials.py](../tests/test_materials.py) cover the two-block example, rotated and distant bodies, incomplete data and BOM output. [Cut-list tests](../tests/test_fabrication.py) cover grade and density separation.
