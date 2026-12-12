# Offline 3D inspection

Request `viewer` in `export_manufacturing_package`, then open `viewer.html` directly in a modern WebGL 2 browser. The file carries the model geometry, feature details, parameters, optional previous revision and conflict information. Treat it as confidential design data. It makes no remote requests, requires no server and cannot edit a live CAD project.

![Nine-component planetary assembly opened in a local WebKit window](viewer.png)

## Controls

| Action | How |
| --- | --- |
| Orbit, pan, zoom | Drag, right-drag, scroll. On touchscreens, drag or use two fingers. |
| Orient | Use Iso, Front, Right or Top. Press F to fit the visible objects. |
| Inspect | Choose Part, Solid, Face or Edge and click the model. Press Esc to clear. |
| Show or hide | Use the assembly tree checkboxes. Click a part name to select it. |
| Inspect construction | Expand a feature for its input IDs and original arguments. Parameters show their source values or expressions. |
| Review acceptance | Expand Acceptance for CAD-IR targets, tolerances, measurements and results. Select a component link to isolate and fit it. Choose Whole model or Show all to restore the assembly. |
| Clip and separate | Select a section axis, then drag the plane through the model. X-ray fades solids. Explode separates assembly components. |
| Measure | Select two visible surface points. The readout reports an approximate mesh distance in millimetres. |
| Check interference | Red points mark volumetric overlap centroids. Click a reported pair to isolate it. A centroid can lie outside a concave overlap. |
| Compare | Include the optional `previous` revision number in the export request. Compare shows the previous geometry as an orange overlay in the same coordinate frame. |
| Save an image | Save PNG downloads the 3D canvas at 3840 pixels on its longer side. It excludes the tool panels. |

The clip plane opens a visual section without generating cap faces. Explosion is for inspection only. Comparison and measurement reset exploded displacement. The viewer integrates lengths, areas and volumes on the B-Rep for selected entities and rounds them for display. A face shared by adjacent split solids belongs to every incident solid. Selecting that face in Solid mode reports the ambiguity. Pick an unshared face to identify the body. Picking uses display triangles and sampled edges. Visibility, placement and selection are transient. Selections cannot be used as persistent topology references in a model plan.

WebGL buffers store each part relative to its own bounding centre. Separate offsets place the parts in the assembly. The page warns when the estimated float32 spacing at a scene limit reaches 0.001 mm. That spacing indicates coordinate precision risk, especially for distant geometry in the previous revision. It is not an error bound for mesh picking or depth-buffer visibility. Verify close clearances on the CAD geometry.

## Acceptance checks

The viewer export embeds the current revision's check rows from `report.json`. Each row identifies the metric, its units, the resolved target, symmetric tolerance, measured value, absolute error and reported verdict. Expand **Selectors** for the exact geometric criteria used by local checks. Numbers retain the report precision, including very small tolerances. The values describe the CAD model. Physical inspection requires separate measurements.

Selecting a part, solid, face or edge highlights rows scoped to that component. The link uses the full component path, so two parts with the same leaf name stay distinct. A check without a component applies to **Whole model**. Clicking a check's scope clears comparison, explosion, clipping and point measurement to show the current geometry. The link selects the owning component. It does not identify a persistent face or edge. Display changes never recalculate a verdict.

Python callers can supply `checks=model.report["checks"]` to `export_viewer`. Without report rows, the original plan targets and tolerances appear with **No result**. A measurement without a pass flag is **Unrated**. The viewer never substitutes mesh distances or infers a pass from the displayed numbers. With no requirements the section stays hidden.

## Agent images

`render_multiview` returns four PNG views alongside the geometry report. Export format `png` writes `front.png`, `side.png`, `top.png` and `iso.png`. Front looks from −Y, right from +X, top from +Z and isometric from (+X, −Y, +Z). Each projection fits its own extents. Pixel distances across views have no common scale. Width must be an integer from 256 to 4096. Height is three quarters of width, rounded.

The Python function `opencad.viewer.render_multiview(parts, directory, width)` returns a calibration dictionary keyed by `front`, `side`, `top` and `iso`. PNG exports store it under `views` in `manifest.json`. The MCP tool returns this manifest alongside the four images. Each entry includes its `file`, `width_px`, `height_px`, `projection` (orthographic), `mm_per_pixel` and camera registration.

Pixel (0, 0) is the centre of the first pixel at top left. The viewport's world reference point `world_center_mm` projects to `center_px`. This pixel pair may contain a fractional offset from antialiasing. Use the recorded axes to project a world point in millimetres.

```python
import numpy as np

def project(view, point_mm):
    delta = np.asarray(point_mm) - view["world_center_mm"]
    u, v = view["center_px"]
    u += delta @ view["right_axis"] / view["mm_per_pixel"]
    v -= delta @ view["up_axis"] / view["mm_per_pixel"]
    return float(u), float(v)
```

`toward_camera` is the unit vector from the object toward the observer. Motion along this axis changes depth without changing projected coordinates. Pixel distances express projected separation only. A single image cannot recover depth, and a point can be hidden by a nearer surface.

The CPU renderer uses a single-threaded, Numba-compiled depth buffer, smooth shading within each face, visible B-Rep face boundaries and supersampling up to 1920 pixels wide. It runs without a display server, graphics context or external viewer. Compilation adds a first-use cost. Both paths tessellate private copies with Open CASCADE and never change source geometry. Maximum chord deflection is requested as one four-thousandth of each part's bounding diagonal with a floor of 0.00001 mm. Angular deflection is 0.12 radians. The edge overlay also limits chord error using each edge’s arc length and a circular step of about 5.6 degrees. Closed edges have at least 64 sample intervals. Those display settings are independent of manufacturing tolerances. Each revision is limited to two million triangles and each part to 1.5 million. Wire-only parts, empty scenes and failed face tessellations return explicit errors.

## Implementation and licensing

[Three.js](https://threejs.org/docs/) provides scene management, clipping, orthographic projection, ray casting and OrbitControls. The [three-cad-viewer](https://github.com/bernhard-42/three-cad-viewer) project was also considered for its CAD-specific controls. OpenCAD uses Three.js directly so a self-contained export can expose exactly the B-Rep metadata and comparison payload generated by the backend. The static page renders on interaction. A content security policy permits only the hashed application script and style sheet and prevents network connections. All model data enters the page as escaped JSON and text nodes.

The bundled dependency is `three@0.187.0` under the [MIT license](../src/opencad/viewer/THREE-LICENSE.txt). Each generated page includes the full notice. The upstream triangle closest-point implementation credits Christer Ericson, *Real-Time Collision Detection*, section 5.1.5, © 2005 Elsevier. No CAD viewer application code was copied. Node and esbuild are required only to regenerate the vendored subset. In a clean temporary directory containing a copy of `src/opencad/viewer/three-entry.mjs`, run

```sh
npm install --ignore-scripts --no-audit --no-fund --save-exact three@0.187.0 esbuild@0.28.2
npx --no-install esbuild three-entry.mjs --bundle --format=iife --global-name=THREE --minify --target=es2021 --outfile=three.min.js
```

Compare the bundled file and `node_modules/three/LICENSE` before updating the repository. The current SHA-256 of `three.min.js` is `89aa6a8c9310731fd8f593d8199884ecd1bf68637315ac80d0df3652c42a9a36`.

## Verification

Run `python -m pytest -q tests/test_viewer.py` for the offline document, geometry provenance, shared-face ownership, small bores, pixel registration, occlusion and bounds checks.

On a Mac with Swift, WebGL 2 and an active desktop session, run

```sh
OPENCAD_TEST_WEBKIT=1 python -m pytest -q tests/test_viewer_webkit.py
```

The browser test opens a generated assembly in a temporary offscreen WKWebView. It checks CSP violations, inert untrusted text, pass and fail badges, missing measurements, selector details, links between checks and components, projection changes, zoom, component, solid, face and edge picking, two-point distance, hiding, sectioning, explode, X-ray, comparison, conflict isolation and high-resolution PNG encoding. It intercepts the image before the browser download step. This check passed on the initial macOS ARM64 host. Interactive behavior on other platforms requires separate acceptance.
