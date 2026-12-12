# Editable FreeCAD documents

This optional exporter requires an installed, trusted **FreeCADCmd** executable with the Part and Spreadsheet modules. Stock OpenCAD modeling works independently. The macOS arm64 qualification run used an isolated conda-forge FreeCAD 26.3 installation with Python 3.13. The integration tests saved two variants, reopened documents, changed the native spreadsheet from a 4 mm diameter to 10 mm and verified that the driven radius and cut volume updated after saving and reopening. A separate test exercised a sphere, cone, intersection, union, translated instance and static compound. Other platforms and versions require separate evidence.

Set the host environment variable `OPENCAD_FREECAD_CMD` to the absolute executable path or put `FreeCADCmd` or `freecadcmd` on a trusted PATH. On macOS the adapter also checks `/Applications/FreeCAD.app/Contents/Resources/bin/freecadcmd`. An explicit invalid override disables discovery. The capability flag reports executable discovery only.

Request `fcstd` in `export_manufacturing_package` to create `model.FCStd`. A minimal editable tube plan follows.

```json
{
  "name": "bushing",
  "parameters": {"od": 24, "id": 10, "length": 14},
  "features": [
    {"id": "stock", "op": "cylinder", "args": {"radius": "=od/2", "height": "=length"}},
    {"id": "bore", "op": "cylinder", "args": {"radius": "=id/2", "height": "=length"}},
    {"id": "tube", "op": "cut", "inputs": ["stock", "bore"]}
  ],
  "exports": ["fcstd", "step"]
}
```

The intended result is a native Part document with a **Parameters** spreadsheet. Column A lists CAD-IR names. Edit independent numeric cells in column B, then recompute. Dependent cells contain formulas. Native expressions convert these unitless values to millimetres at the feature boundary. Literal dimensions remain directly editable in FreeCAD. Preserve the accompanying `plan.json` for replay in OpenCAD. Changes in FreeCAD do not synchronize back to the plan.

| CAD-IR | Native representation |
| --- | --- |
| `box`, `cylinder`, `cone`, `sphere` | Editable Part primitives |
| `cut`, `fuse`, `intersect` | Binary Part Boolean with Base and Tool links |
| `translate` | A linked Part compound with editable placement |
| `assembly` | A static Part compound referencing its members |

The exporter rejects other operations, nonzero global origins, joints, mates, per-component material overrides and outputs without solids. Place geometry using explicit translations. Material, datums, checks, assumptions and manufacturing metadata remain in the adjacent JSON records. No assembly solver, color transfer, Sketcher constraints or FreeCAD-to-IR import is claimed.

## Worker contract

The server supplies a fixed, application-owned Python script to FreeCADCmd. Only JSON data varies. It compiles arithmetic from a restricted syntax tree to numeric constants, spreadsheet references and arithmetic operators. The process uses a private working directory, isolated preferences, a reduced environment, closed stdin and a 90-second timeout. No executable or script is accepted from a plan. The host installation and its bundled startup code must be trusted. These steps do not create an operating-system sandbox.

The worker saves, closes, reopens, recomputes and checks the declared outputs. OpenCAD checks archive integrity and compares solid count and sorted per-solid volumes against its independent build before atomic publication. The numerical consistency guard uses relative tolerance `1e-7` and absolute tolerance `1e-9 mm³`. This check cannot detect shifts or guarantee shape equivalence. Engineering acceptance still depends on the model-specific checks and inspection of the native result.

Run `python -m pytest -q tests/test_freecad.py` to verify translation, command isolation and failed-save handling. The real test exports two parameter variants and checks that the files retain spreadsheet bindings and native feature nodes. It skips when FreeCADCmd is absent.

Implementation references include the [headless CLI](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Headless_FreeCAD.md), [expression grammar and units](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Expressions.md), [native Part example](https://github.com/FreeCAD/FreeCAD-documentation/blob/main/wiki/Drawing_API_example.md) and [FreeCADCmd script import behavior](https://github.com/FreeCAD/FreeCAD/issues/31734). The exporter uses an external installation and distributes no FreeCAD binaries or source.
