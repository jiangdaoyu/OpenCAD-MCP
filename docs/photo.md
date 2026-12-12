# From a calibrated image to an editable plate

`fit_reference_plate` takes a filled, axis-aligned plate in a PNG or JPEG and returns a proposed CAD-IR feature tree. It estimates the rectangular outline, one common corner radius and up to 32 circular openings. Supply the thickness separately. A single view cannot establish depth, threads, hidden features or whether a background-coloured disk is an opening. Review the candidate and check critical dimensions against an independent source before fabrication.

## Try an existing render

Use the unchanged `top.png` and its own `manifest.json` from a [PNG package](viewer.md). This example uses the [bearing mount](../examples/drawing_mount.json) with its specified 22 mm thickness. To reproduce from a clean checkout, the example creates the source package in a temporary directory if the demonstration files are absent. Only the top image, its view calibration and the independently supplied thickness reach the fitter.

```python
import base64
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from opencad.engine import build
from opencad.ir import Plan
from opencad.manufacture import package
from opencad.photo import fit_plate

with TemporaryDirectory() as scratch:
    source = Path("artifacts/demo-a2/mount")
    if not (source / "top.png").is_file():
        source = Path(scratch)
        original = Plan.model_validate_json(Path("examples/drawing_mount.json").read_bytes())
        package(build(original), source, formats=["png"], width=1920)
    data = base64.b64encode((source / "top.png").read_bytes()).decode("ascii")
    view = json.loads((source / "manifest.json").read_bytes())["views"]["top"]
    result = fit_plate(data, thickness_mm=22, view=view)

if result["status"] == "ambiguous":
    raise ValueError(result["ambiguities"])
print(result["outline"], result["holes"], result["assumptions"])
candidate = Plan.model_validate(result["plan"])
print(candidate.parameters)
model = build(candidate)
print(model.report["total"]["volume"])
```

For a saved mount package the same fit can be run from a terminal.

```sh
opencad fit-plate artifacts/demo-a2/mount/top.png --thickness-mm 22 \
  --manifest artifacts/demo-a2/mount/manifest.json
```

To use an independent scale, supply `--calibration X1 Y1 X2 Y2 --scale-mm DISTANCE`. Use two points on the plate plane at least 20 pixels apart with a known separation in millimetres. Either calibration method suffices. Passing both checks them against one another. Ambiguous fits yield a JSON explanation, a null plan and CLI exit code 1. A candidate response can be saved as JSON and passed to `opencad validate` after review.

For MCP, call `fit_reference_plate` with raw `png_or_jpeg_base64`, `thickness_mm`, optional `name`, and either `view` or the pair `scale_mm` and `calibration` (two `[x,y]` arrays). The Python argument for image data is `data`. The tool runs locally. It makes no project changes. Check `status`, inspect the measurements and assumptions, then pass the reviewed `plan` to `validate_modeling_plan`. Set independent design checks where available. A successful rebuild only confirms the proposed geometry can be constructed.

## Coordinates and uncertainty

Pixel (0, 0) is the centre of the top-left pixel. Pixel Y increases downwards. The candidate's local origin is the lower-left bounding corner on its bottom plane, with X right, Y up and Z through the thickness. The plan exposes `length`, `width`, `thickness`, optional `corner_radius` and independent `h1_x`, `h1_y`, `h1_radius` parameters for each numbered hole. These drive a box, optional vertical-edge fillets and individual translated cylindrical cuts. Hole numbers follow fitted X then Y. No symmetry, nominal pitch or standard hole size is inferred.

| Result | Interpretation |
| --- | --- |
| `size` | Original pixel width and height |
| `scale.mm_per_pixel` | Orthographic view scale when available, otherwise known distance divided by pixel span |
| `scale.span_error_mm`, `scale.relative_error` | Absolute difference between view-predicted and supplied distances, and that difference divided by supplied distance. Both are null with only one scale source. |
| `outline` | Millimetre dimensions, bounding corners in pixels, inferred stroke inset, and optionally the lower-left XY position in world coordinates |
| `holes` | Fitted centres and radii in pixels and local millimetres, plus optional world XY centres |
| `rms_px`, `max_error_px` | Residuals of each fitted contour against sampled binary crossings, in pixels, before the stroke adjustment |
| `ambiguities`, `assumptions` | First unresolved issue and the conditions needed for interpretation |

For a measured span of `s` pixels, rounding each endpoint by at most half a pixel per axis changes the span by at most √2 pixels. The reported `endpoint_relative_bound` is √2 / (s − √2). With both scale sources, a discrepancy above √2 × view mm/px yields `ambiguous`. These limits cover endpoint quantization alone. Registration, perspective, lens distortion, reference length error, antialiasing, stroke thickness and tessellation can cause larger errors. A low residual can accompany a biased dimension. Verify that the view metadata belongs to the exact unscaled image.

## Accepted references and limits

Use a level orthographic XY view with square pixels, one uniformly coloured face, a clear margin and a plain contrasting background visible through openings. Input is limited to 6,000,000 base64 characters, 12 megapixels and 16,384 pixels per axis. Supply a single opaque, upright frame. Invalid data, unsupported view axes, dimension mismatches or missing calibration raise input errors.

The fitter separates colours by distance to the border, checks connected regions and samples row and column transitions. It minimizes signed distance to a rounded rectangle and fits circles by centred least squares. A contrasting rim around most boundary pixels triggers an assumed half-pixel inset to approximate the centre of a one-pixel outline. Other stroke widths can bias both the envelope and the bores.

The plate must span at least 32 pixels per axis. Corner fits below 2.5 pixels are treated as unresolved and modelled sharp. Each opening must span at least eight pixels on both axes. Fits require RMS residual at most 0.75 pixels, peak residual at most 1.6 pixels and at least two pixels of web remaining after observed boundary deviations. Multiple components, strong markings, slots, low contrast, near-circular outer profiles and unsupported contours can return `ambiguous`. Fine details can also vanish below the sampling threshold. Rectify perspective and verify scale independently for camera images. The tool cannot reliably identify every perspective error or distinguish circular markings, blind pockets and through holes from appearance alone.

## Reproducible checks

Local 1920 × 1440 top renders used 0.05813953 mm/px. Both nominal plates measured 96 × 56 mm with 6 mm corners in the source plans. The image fits returned 96.047 × 56.047 mm and 6.090 mm corners. Both rebuilt as valid OCCT solids. Values below are local millimetres rounded for comparison.

| Source | Expected centres | Fitted centres | Expected radii | Fitted radii |
| --- | --- | --- | --- | --- |
| [Mount](../examples/drawing_mount.json) | (18, 28), (78, 28) | (18.019, 28.027), (78.019, 28.027) | 8, 8 | 7.994, 7.994 |
| [Plate](../examples/plate.json) | (14, 28), (82, 28) | (14.019, 28.026), (82.021, 28.028) | 5, 5 | 4.996, 4.996 |

On that mount image, `--calibration 444 720 1476 720 --scale-mm 60` agrees with the view scale. Deliberately entering 61 mm instead yields a 1 mm discrepancy above the 0.0822 mm endpoint allowance and suppresses the plan. These observations describe controlled renders. Physical camera accuracy remains unverified.

Run `python -m pytest -q tests/test_photo.py` for fresh rendered examples, monochrome PNG and JPEG references, exact B-Rep rebuild and parameter edits, calibration conflicts, ambiguous contours, tight openings and invalid inputs.
