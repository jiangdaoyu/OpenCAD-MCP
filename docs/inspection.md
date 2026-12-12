# Dimension inspection CSV

Add `inspection` to the requested export formats for a plan with at least one declared `check`. OpenCAD generates `inspection.csv` and includes its SHA-256 in the package manifest. Existing export defaults and CAD-Bench file lists stay unchanged.

```sh
opencad build examples/plate.json --formats step inspection
```

You can request STL or 3MF alongside the inspection sheet in either order. Each mesh writer tessellates a separate copy. Bound measurements use the analytic geometry even when the caller has already triangulated the model. The CSV always reports design checks on the B-Rep. Inspect a printed part separately.

For an existing MCP project use `export_manufacturing_package` with arguments such as `{"project":"mount_plate","formats":["step","inspection"]}`. To include the sheet in the plan's default package set `"exports":["step","brep","inspection"]` in CAD-IR. Explicit format lists override the plan's list.

The [plate example](../examples/plate.json) has six checks. A local run produced the following rows, shown here with selected columns.

| Index | Metric | Unit | Target | Measured | Tolerance | Status |
| ---: | --- | --- | ---: | ---: | ---: | --- |
| 0 | x | mm | 96 | 96 | 0.02 | PASS |
| 1 | y | mm | 56 | 56 | 0.02 | PASS |
| 2 | z | mm | 8 | 8 | 0.01 | PASS |
| 3 | diameter | mm | 10 | 10 | 0.01 | PASS |
| 4 | face_distance | mm | 8 | 8 | 0.01 | PASS |
| 5 | volume | mm³ | 41504.14162279794 | 41504.14162279774 | 0.01 | PASS |

## Reading a row

Each row represents one CAD-IR check in declaration order. Repeated metrics remain separate. Use a CSV reader with UTF-8 encoding, comma separator and standard double-quote escaping.

| Columns | Meaning |
| --- | --- |
| `model`, `check_index` | Plan name and zero-based index into `plan.json` and `report.json` checks. |
| `scope`, `component` | A `component` check names the final placed component, including its assembly path. A `total` check covers all outputs and leaves the component field blank. |
| `metric`, `unit` | Extents, diameter, edge length, face distance and wall chord use mm. Surface area and face area use mm², volume uses mm³ and mass uses kg. Mass requires a known density for the checked material or materials. |
| `target`, `measured` | Resolved nominal value and the measurement of the placed CAD geometry. |
| `deviation`, `error` | Signed measured minus target and its absolute value. The plate volume above has deviation approximately −2.04 × 10⁻¹⁰ mm³. |
| `tolerance`, `lower_limit`, `upper_limit`, `status` | Symmetric absolute tolerance and target minus/plus that tolerance in the row's unit. The engine reports `PASS` when the unrounded absolute error is at most the tolerance, including equality. |
| `selector`, `second` | Resolved geometric selection criteria in compact JSON. The second selector identifies the other face for a face distance. Unused fields are empty. |
| `source_check` | Original CAD-IR check as a JSON object, omitting null fields. This preserves target and selector expressions such as `=bore` inside a text cell. |

The writer escapes spreadsheet-sensitive text labels with a leading apostrophe. Negative numeric deviations remain numeric. Read embedded JSON fields **after** parsing the CSV. Use the recorded status when a spreadsheet displays fewer digits than the model report.

## Scope and failures

The exporter remeasures the current placed B-Rep through the same inspection routines as the build. It rejects missing checks and inconsistent measured rows, parameters or component sets before opening the sheet. Normal accepted builds stop on a failed check. A Python diagnostic model built with `build(plan, accept=False)` can preserve failing rows as `FAIL` using `write_inspection(model, path)` from `opencad.inspection`. The writer expects a new file path.

These are CAD measurements. A wall chord samples one inward ray at a face location. Compound volume and mass can include overlaps. The sheet conveys the model's symmetric tolerances only. Physical part inspection, measurement uncertainty, GD&T evaluation and native SOLIDWORKS readback remain separate activities.
