# Metric joint selection and clearances

Use `metric_joint` for a through-fastened stack with one fully threaded hexagon head screw (component `bolt`), one regular hexagon nut and two normal-series plain washers. The six coarse thread sizes cover 80 diameter and length combinations. The generator returns **four individually selectable solids**. Supply the clamped parts separately.

```python
from opencad.mechanics import build, fastener_catalog, fastener_schedule

print(fastener_catalog()["M8"])
params = {"diameter": 8, "length": 30, "grip": 16}
schedule = fastener_schedule(params)
print(schedule["fit"], schedule["items"])
solids = build("metric_joint", params)
```

The M8 example uses a Ø9 mm clearance hole through the plates. Its nominal radial clearance around the screw is 0.5 mm in the plates and 0.2 mm inside each washer. The stack consumes 26 mm measured from the underside of the head, leaving 4 mm or 3.2 pitches beyond the nut. The next shorter length in the catalogue is 25 mm and falls short of the outer nut face.

| Reference family | Nominal designation | Quantity | Local component names |
| --- | --- | ---: | --- |
| ISO 4017 hexagon head screw | M8x1.25x30 | 1 | `bolt` |
| ISO 4032 regular nut | M8x1.25 | 1 | `nut` |
| ISO 7089 plain washer | M8 | 2 | `head_washer`, `nut_washer` |

The procurement lines identify nominal size and geometry. Material, property class, finish, tolerance class, supplier and stock status are unspecified. No load, preload, torque, fatigue life or standards certification is implied.

## Selecting dimensions

- `diameter` selects 5, 6, 8, 10, 12 or 16 mm. Coarse pitch and the other dimensions follow from this selection. In `fastener_catalog()` look up `M5`, `M6`, `M8`, `M10`, `M12` or `M16`.
- `length` is the nominal under-head length in mm. Select it from the returned `lengths`. The catalogue does not silently round a length or substitute another size.
- `grip` is the combined thickness of the clamped plates in mm, excluding both washers. The plate stack occupies Z = 0 to Z = grip, centred on the Z axis. The screw head is below the lower washer and the nut is above the upper washer.
- `fit.clearance_hole_mm` gives the medium-series plate through-hole diameter. `plate_radial_clearance_mm` and `washer_radial_clearance_mm` are the corresponding nominal half-differences from the major diameter. This is a clearance-hole check. There is no tapping operation.
- `fit.minimum_length_mm` is grip plus two washer thicknesses plus nut height. The generator requires the tip to reach at least the outer nut face. `shortest_catalog_length_mm` is the first listed length meeting that geometric condition. `projection_mm` and `projection_pitches` measure nominal protrusion. A flush tip is allowed in this envelope model. Extra thread projection, incomplete threads at the ends, assembly variation and tool access need separate review.

## Two-plate CAD-IR example

This plan builds two 8 mm discs around the fastener. Use `check_assembly_interference` on the resulting assembly. Changing `hole` to 7.5 produces two positive overlaps with the Ø8 mm shank. At 9 mm the nominal stack has bearing contact and no volume overlap.

```json
{
  "name": "Joint",
  "parameters": {"t": 8, "hole": 9},
  "features": [
    {"id": "blank", "op": "cylinder", "args": {"radius": 30, "height": "=t"}},
    {"id": "drill", "op": "cylinder", "args": {"radius": "=hole/2", "height": "=t"}},
    {"id": "bottom", "op": "cut", "inputs": ["blank", "drill"]},
    {"id": "top", "op": "instance", "inputs": ["bottom"], "args": {"offset": [0, 0, "=t"]}},
    {"id": "hardware", "op": "mechanical", "args": {
      "kind": "metric_joint", "params": {"diameter": 8, "length": 30, "grip": "=2*t"}
    }},
    {"id": "joint", "op": "assembly", "inputs": ["bottom", "top", "hardware"]}
  ]
}
```

The path `joint.hardware.head_washer` selects the lower washer. Use an `instance` of `hardware` to place the same four components on another axis.

## Assembly schedule

The [double-plate model](../examples/bolted_mount.json) instances a single kit twice inside a nested assembly. Its 10 bodies remain individually selectable. The two plate layers each have 9 mm bores. The bolts are smooth envelopes of 8 mm diameter. The selected 30 mm length gives 4 mm projection at a 16 mm grip. Use exact interference checks on the final poses.

The `hardware` section of the geometry report and `hardware.json` in the export list each actual kit path and aggregate bolt, nut and washer counts. The example has two screws, two nuts and four washers. `procurement.csv` keeps entries separate by reference, designation, material name and density. The per-component `bom.csv` remains available. Assembly grouping and rigid instances preserve identity. Modifying geometry through a Boolean or creating a compound from a kit removes its purchase identity. The schedule describes the specified grip and clearance independently of plate geometry. Check actual positions, stack and tolerances before procurement.

## Representation and sources

`representation` is `simplified`. The screw shank and nut bore meet at the nominal major diameter. The model leaves out thread teeth, runout, head radii, chamfers, tolerances and surface details. It uses nominal head height, across-flats sizes, maximum regular-nut height, washer bore and outside diameter reference sizes, and nominal washer thickness. Resulting mass and inertia describe these ideal solids. For explicit helical surfaces see the separate [bolt and nut generators](mechanics.md#thread-geometry). Those use a model-specific V-profile and do not establish a standardized fit.

The selection is a small set of dimensional facts. It contains no supplier CAD files or reproduced standards text.

- Head widths and heights use the ISO column in the [UGATU screw dimensional comparison](https://www.ugatu.com/media/uploads/pdf/fichas-tecnicas/ISO_4017_DIN_933.pdf). In particular the M10 and M12 widths are 16 and 18 mm. The available combinations follow the selected size ranges in [JENPEX's fully threaded screw catalogue](https://www.jenpex.sk/en/products/fasteners/screws/din-933-iso-4017/).
- Coarse pitch, nut height and across-flats dimensions follow the [RoyMech regular-nut table](https://www.roymech.co.uk/Useful_Tables/Screws/iso-hexagon-bolts-nuts-washers/) and were cross-checked against the [ISO 4032 preview](https://standards.theiteh.com/catalog/standards/iso/1d8f87aa-0388-4a7c-a4a5-802a81b2555a/iso-4032-2023).
- Plain washer dimensions follow [Kova's ISO 7089 data](https://www.kova.in/technical-information/din125a/). Plate-hole diameters use the medium series in the [Albany County Fasteners clearance chart](https://www.albanycountyfasteners.com/media/6b/b8/g0/1764944339/clearance-hole-chart.pdf?ts=1764944339#page=2).

Run `python -m pytest -q tests/test_fasteners.py` for all 80 combinations, nominal volumes and extents, joint stack checks, component names, inadmissible lengths and the two-plate example.
