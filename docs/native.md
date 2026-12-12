# Windows SOLIDWORKS bridge

**Experimental.** The independent CAD backend works without this service. The bridge transport, IR translation and COM call contracts have offline tests on Apple Silicon, including an actual HTTPS loopback transfer against a simulated job. No licensed SOLIDWORKS desktop or remote Windows machine was available for this validation. No version, native file, feature, extension or cross-engine match is certified. See [upstream research](native-research.md).

## Deployment

Use a dedicated, authorized Windows interactive account with an empty, running SOLIDWORKS desktop. Keep other projects and untrusted templates or add-ins out of this session. The service attaches to that application and refuses a job if any document is already open. The local and remote modes use the same service and job protocol.

1. Install the package with its `native` extra on Windows, for example `python -m pip install ".[native]"` in an isolated environment from this checkout.
2. Generate a credential with `secrets.token_urlsafe(32)` in a trusted secret manager or isolated local environment. Provision the same value in `OPENCAD_BRIDGE_TOKEN` for the Windows service and the MCP process. Never paste a credential into a tool call, project, screenshot, repository or command history. Give each trusted account a separate service, profile and credential. Local MCP HTTP authorization uses a separate `OPENCAD_HTTP_TOKEN`.
3. Set `OPENCAD_PART_TEMPLATE` to the absolute path of a trusted blank local `.prtdot` with an unambiguous XY reference plane at the origin. For assembly or drawing jobs, also set `OPENCAD_ASSEMBLY_TEMPLATE` to an empty `.asmdot` and `OPENCAD_DRAWING_TEMPLATE` to a `.drwdot` with suitable sheet size and scale. Set up the templates before launching the service. Agent requests cannot select template paths.
4. Start `python -m opencad.native` on the dedicated desktop. The default endpoint is `http://127.0.0.1:8765`. On the same PC the MCP client can use this default. Stop with Ctrl+C after closing open leases. A per-account lock prevents simultaneous service instances.

For a Mac on a controlled private network, provision the following variables through the respective launch environments. Use a certificate whose subject alternative name contains the Windows host's private IP. Restrict inbound Windows firewall access to the Mac or a managed VPN. Use an encrypted tunnel to loopback if a private endpoint certificate is unavailable.

| Process | Variable | Example or scope |
| --- | --- | --- |
| Windows | `OPENCAD_BRIDGE_HOST` | `192.168.10.20`, IPv4 only |
| Windows | `OPENCAD_BRIDGE_PORT` | `8765` |
| Windows | `OPENCAD_BRIDGE_CERT`, `OPENCAD_BRIDGE_KEY` | Certificate chain and private key PEM files readable only by the service account |
| Mac MCP | `OPENCAD_BRIDGE_URL` | `https://192.168.10.20:8765` |
| Mac MCP | `OPENCAD_BRIDGE_CA` | Optional path to a trusted CA PEM. Default uses system trust. Never disable certificate checking. |

The client accepts literal loopback addresses or HTTPS on RFC 1918 addresses only. It disables ambient proxies and redirects. The server rejects browser Origin headers and requires bearer authentication on every action, including discovery. An authenticated user controls the dedicated CAD session. The session identifier is an additional secret capability. This design targets a single trusted operator per service, with no internet listener, multi-tenant identity system or automatic network scanning. See the [OWASP REST security guidance](https://cheatsheetseries.owasp.org/cheatsheets/REST_Security_Cheat_Sheet.html).

## Tool and wire contract

Call MCP `solidworks_bridge(action, data)`, or use Python `opencad.native.request(action, data)`. The wire operation is an authenticated POST to `/v1/{action}` with a JSON object. Errors return a non-200 status and an `error` string. Job failures arrive in the status object. Local `opencad.native.capabilities()` describes the adapter contract without connecting. Its configured flag reports token presence. Calling the remote capabilities action tests reachability and credentials. Only a successful live job establishes desktop availability.

| Action | Required data | Result |
| --- | --- | --- |
| `capabilities` | `{}` | Protocol, operations, format list, limits, JSON Schema per action |
| `open` | `{}` | Random session ID and idle lifetime in seconds |
| `submit` | `session`, `plan`, optional `request_id` and `options` | Job ID and state. A repeated request returns the existing job. A key reused for another payload returns 409. |
| `revise` | `session`, `source_job`, `source_sha256`, `checks`, one or more edits and optional `part`, `request_id` | New job for a verified private copy. See [native revisions](#native-revisions). |
| `status` | `session`, `job` | State, latest stage and completed part count while running, and on completion measurements, checks, feature names, warnings, revision and file manifest |
| `cancel` | `session`, `job` | Updated state. Poll until terminal. |
| `download` | `session`, `job`, `name`, optional byte `offset` | Base64 chunk, chunk SHA-256, complete file SHA-256, total bytes, offset and next_offset or null |
| `close` | `session` | Invalidates lease and removes its files. Returns 409 if any job is outstanding. |

A minimum client example follows. Keep the plan alongside downloaded files for parametric edits. In MCP, send the same dictionaries as `data`. The Python convenience reader returns verified bytes in memory. It does not accept local destination paths.

```python
import time
from opencad.native import request, read_artifact

plan = {
    "version": "1.0", "name": "Plate", "parameters": {"length": 40},
    "features": [
        {"id": "stock", "op": "box",
         "args": {"length": "=length", "width": 20, "height": 8}}
    ],
    "checks": [
        {"metric": "x", "target": "=length", "tolerance": 0.005},
        {"metric": "volume", "target": "=length*20*8", "tolerance": 0.05}
    ],
    "exports": ["step"]
}
session = request("open")["session"]
submission = {"session": session, "request_id": "plate-01", "plan": plan}
job = request("submit", submission)["job"]
query = {"session": session, "job": job}
while True:
    report = request("status", query)
    if report["state"] not in ("queued", "running", "cancelling"):
        break
    time.sleep(0.5)
if report["state"] == "done":
    artifacts = {name: read_artifact(session, job, name) for name in report["files"]}
request("close", {"session": session})
if report["state"] != "done":
    raise RuntimeError(report)
```

A dropped connection does not cancel a job. Reuse the session and request ID with the same submission if the acknowledgment was lost. Resume downloads at the last confirmed `next_offset` and verify both the chunk and complete hashes. To retry a terminal failure intentionally, supply a new request ID. Sessions are in memory and expire after an hour idle once all jobs have finished. A service restart invalidates them. Normal shutdown removes artifacts. After a crash the operator may need to remove abandoned job directories under `%LOCALAPPDATA%\OpenCAD-MCP\bridge` when the service is off and documents are closed. The audit log records events, times, opaque job identifiers, payload digests and outcomes. Keep the profile private and apply local retention controls.

## Native revisions

The experimental `revise` action opens a private copy of a completed solid SLDPRT generated in the same bridge session. It accepts a zero-based **part** index from the completed job's file manifest and an exact SHA-256 digest. Paths, file uploads, macros, arbitrary COM names, sheet and surface conversions, weldments, assemblies and drawings cannot be used as revision sources. To revise one part from a multi-part submission, select its individual SLDPRT. The associated assembly and drawing stay unchanged.

Get the parent job's completed `status` before closing the session. Each item of `features` identifies its `part`, original `source`, `native` feature name and allowed `edits`. Reuse the returned name exactly. The service resolves the named feature on every edit. No face, edge or feature-tree position is used for selection. A single blind extrusion can expose `depth_mm`. A profile consisting of a single full circle can additionally expose `radius_mm`. The radius operation edits the underlying sketch geometry. It does not add a driving constraint.

Insert the following snippet in the plate example above, after checking that `report["state"] == "done"` and before calling `close`. The original plate remains downloadable. Use `status`, `download` and `cancel` on the new job as usual. Download both revisions before closing the session.

```python
stock = next(f for f in report["features"] if f["source"] == "stock" and f["part"] == 0)
assert "depth_mm" in stock["edits"]
update = {
    "session": session,
    "source_job": report["job"],
    "source_sha256": report["files"]["part0.SLDPRT"]["sha256"],
    "part": 0,
    "request_id": "plate-02",
    "new_configuration": "ThickPlate",
    "depths_mm": {stock["native"]: 10},
    "checks": [
        {"metric": "z", "target": 10, "tolerance": 0.005},
        {"metric": "volume", "target": 8000, "tolerance": 0.05}
    ]
}
new_job = request("revise", update)["job"]
while True:
    revised = request("status", {"session": session, "job": new_job})
    if revised["state"] not in ("queued", "running", "cancelling"):
        break
    time.sleep(0.5)
if revised["state"] == "done":
    revised_files = {name: read_artifact(session, new_job, name) for name in revised["files"]}
else:
    print(revised["state"], revised.get("error"))
```

- Use `depths_mm` for blind extrusion depths and `radii_mm` for a single-circle profile. Both maps accept positive millimetre values keyed by the parent's native feature names. Each has a limit of 32 entries.
- Provide at most one of `new_configuration` and `activate_configuration`. The former creates and selects a configuration, the latter selects an existing one. With neither, edits use the active configuration. Configuration creation or selection can be the sole change. Only the selected configuration is checked. Sketch and feature edits may also affect other configurations in the new copy.
- Supply 1–32 numeric `checks` for the **revised** part. The original acceptance criteria are superseded explicitly. Supported metrics are `x`, `y`, `z` in mm, `area` in mm², `volume` in mm³ and `mass` in kg when the source has CAD-IR density. Each target is positive, with an absolute non-negative tolerance. CAD-IR parameters and the numeric global equations saved in the original part do not automatically synchronize with native edits. Update the original plan separately for reproducible plan-based regeneration.
- The bridge checks the manifest, copies the file into an isolated job directory, verifies its digest again and opens only that copy. It rebuilds, checks for feature errors, saves a new SLDPRT, closes and reopens it, verifies each edited value within 0.000001 mm and compares the solid to the supplied engineering criteria. The dimension read-back threshold checks data transfer. Engineering acceptance depends on the supplied tolerances.
- A completed job contains `part0.SLDPRT`, `part0.step` and a `lineage` record identifying the source, requested configuration and dimension changes. Use this job as another revision source if desired. On failure no revised artifacts are published. The original job stays available until lease cleanup. Reuse the original request ID after a dropped acknowledgment.

The [revision API notes](native-research.md#editing-an-existing-part) document the COM contracts. Offline fakes exercise the edit sequence, stale digest rejection, rollback paths and read-back failures. A live pin test requires an authorized dedicated desktop, `OPENCAD_TEST_SOLIDWORKS=1` and additionally `OPENCAD_TEST_SW_REVISION=1`. It edits extrusion depth and circle radius, creates a configuration, compares the reimported STEP with the requested volume and height, and verifies that the source file hashes remain unchanged. Live results remain pending.

## Coverage and differences from the independent backend

| Area | Adapter behavior pending live validation |
| --- | --- |
| IR operations | Millimetres. Positive Z boxes and cylinders. XY sketches with explicit numeric lines, three-point arcs, polygons, ellipses, circles and rectangles. Positive blind extrusions, axis-based solid revolutions, translations, binary cut/fuse/intersect. Each part must yield one body. Datum positions and translations are folded into sketch positions. No indexed face or edge references. |
| Parameters and editing | Regenerate from the same CAD-IR with changed parameters. New native sketch and feature nodes are named where possible. Resolved parameters become numeric global equations prefixed with `oc_`. The original expressions and driving links remain in CAD-IR. Native sketches can be underconstrained. [Revisions](#native-revisions) can edit copies of eligible generated solids. No in-place patching of arbitrary existing documents. |
| Assemblies | Select multiple outputs or use `assembly` and translation-only `instance` operations. Select `sldasm` for an assembly. The adapter flattens the tree into individually saved parts built in world coordinates and fixes them at identity transforms. No reusable references, mates or motion solver. |
| Appearance | `options.configuration` creates and activates a named configuration. `material.name` must resolve in the default material database, unless unspecified. `options.rgb` is a normalized three-number array. `options.view` is front, right, top or isometric. |
| Conversions | `options.feature` defaults to `solid`. Explicit alternatives are `sheet_base` for one closed planar base flange per output, `weldment` for inserting a weldment container, and `surface` for uncapped surface extrusion. A sheet base uses the input height for thickness and nominal radius. These conversions have different design semantics. No structural member profiles, bend planning, sheet unfolding or licensed extension calls. |
| Documents | Native SLDPRT retained for every part, closed, reopened and measured. Optional per-part STEP, fixed SLDASM, SLDDRW with third-angle standard views, and one 1920 × 1080 BMP. Download all referenced parts with the original filenames beside their assembly and drawing. Verify external references again after relocation. |
| Checks | Six directional extrema and body mass properties after reopening. Compare x/y/z spans in mm, area in mm², volume in mm³ and mass in kg against user tolerances. Mass uses `material.density_kg_m3`. Component totals include overlaps. Surface conversions support extent and area checks. Failed checks prevent file publication. |
| Rejection | Unsupported features, joints, assembly mates, component material overrides, manufacturing rules, formats, extra fields and discarded feature branches fail explicitly. No generic COM dispatch, VBA, arbitrary file opening or Document Manager. |

`options.formats` may explicitly replace `plan.exports` with a list drawn from `sldprt`, `sldasm`, `slddrw`, `step`, `bmp`. The IR default includes BREP, which requires an explicit override for this service. For example, use `{"formats":["sldprt","step","bmp"],"view":"isometric"}`. A multi-part drawing or screenshot requires assembly output.

## Arc profiles and revolutions

Use the following plan in a `submit` request. The closed semicircle has radius 3 mm and revolves about the positive Y axis. At a full turn its span is 26 × 6 × 26 mm. The centroid of the section lies at radius `10 + 4/π` mm. Multiplying the area by the centroid travel gives a volume of approximately 1001.361732 mm³.

```json
{
  "version": "1.0",
  "name": "ArcRing",
  "features": [
    {"id": "section", "op": "sketch", "args": {"plane": "XY", "entities": [
      {"kind": "arc", "start": [10, -3], "mid": [13, 0], "end": [10, 3]},
      {"kind": "line", "start": [10, 3], "end": [10, -3]}
    ]}},
    {"id": "ring", "op": "revolve", "inputs": ["section"],
     "args": {"start": [0, 0, 0], "end": [0, 10, 0], "angle": 360}}
  ],
  "checks": [
    {"metric": "volume", "target": 1001.361732, "tolerance": 0.01},
    {"metric": "y", "target": 6, "tolerance": 0.005}
  ],
  "exports": ["step"]
}
```

- `arc` also works in an extrusion. Its three ordered XY points are local to the sketch. The middle point selects the desired major or minor arc. Repeated or nearly collinear points and computed centers or radii beyond the native coordinate limits fail before COM.
- Native extrusions point along +Z. The independent engine follows the computed face normal by default. For a profile with arcs, either provide one ordered counterclockwise line and arc loop or set `"direction": [0, 0, 1]` explicitly in the extrusion arguments. Negative Z extrusions are unsupported.
- `revolve` takes one XY sketch in `solid` mode. Its directed axis uses two distinct XYZ points in design coordinates, before applying the plan origin or a subsequent translation. A sketch datum moves only the profile. Both axis points must lie in the sketch plane. The final placed sketch plane must coincide with Z = 0.
- Use a closed profile on one side of the axis. The boundary may touch it. Line and arc loops need exactly matched, unbranched endpoints. Preflight checks for axis crossing include interior extrema of arcs and ellipses. The CAD kernel handles remaining topology checks. Each feature must return one body.
- `angle` defaults to 360 degrees. The signed range is −360 through +360 excluding zero, using the right-hand rule from `start` to `end`. For a partial turn the adapter verifies the sign of the Z centroid, corrects a reversed desktop default once and rejects ambiguous or mismatched results. Near-full turns can have an indeterminate sign within numerical precision. Change the sweep by resubmitting the plan with updated checks. The `revise` action does not offer angle edits.

The [API notes](native-research.md#arcs-and-solid-revolutions) give the COM contracts. Run `python -m pytest -q tests/test_native_revolve.py -k "not live"` for offline simulations and OCCT comparisons. On an authorized, idle Windows desktop with the bridge stopped and the trusted part template configured, enable both `OPENCAD_TEST_SOLIDWORKS=1` and `OPENCAD_TEST_SW_REVOLVE=1` and run `python -m pytest -s -q tests/test_native_revolve.py -k live`. This gated test compares the reopened part and reimported STEP to independent OCCT volume and centroid for 360°, +90° and −90°. Live validation is pending.

## Recovery and verification

One serialized worker queue serves up to 16 leases with 32 jobs per session and 32 queued jobs globally. The request limit is 1 MiB, the per-file publication limit is 128 MiB and the chunk size is 384 KiB. A plan can expand to 256 nodes and 32 parts. Keep ample free space for transient native saves.

Each job starts a disposable Windows process with a COM single-threaded apartment. It checks for visible standard dialogs owned by SOLIDWORKS, pumps messages at task boundaries, suppresses normal save/open prompts and closes only documents it created. It never clicks through modal dialogs or terminates SOLIDWORKS. A blocking COM call may prevent graceful cleanup. The supervisor signals cancellation after 180 seconds or an explicit cancellation, then terminates only its helper after a five-second grace period if necessary. Terminal states are `done`, `failed`, `cancelled` and `timeout`. Check the desktop for dialogs and leftover documents before resubmitting a failed job.

Run `python -m pytest -q tests/test_native_bridge.py tests/test_native_com.py` for offline verification. The loopback test generates a temporary certificate and uses test data only. Live acceptance requires a separate authorized Windows desktop. Stop the bridge first and keep other automation off the desktop while running these direct worker tests.

```powershell
$env:OPENCAD_TEST_SOLIDWORKS = '1'
python -m pytest -s -q tests/test_native_live.py
```

With valid part, assembly and drawing templates, also set `OPENCAD_TEST_SW_FULL=1` to enable the assembly test. The two plate variants compare native measurements with OCCT and reimported STEP. Record actual desktop revision, checks, warnings, hashes and timing in a private test log. Live conversion tests for material, equations, advanced features, non-English templates, Boolean edge cases, drawings after relocation, modal recovery and a Mac-to-Windows network round trip remain outstanding.

### Opt-in Mac-to-Windows round trip

Use [the bridge verifier](../scripts/verify_bridge.py) from the checkout on a Mac with the package installed. Start the service on a dedicated, licensed Windows desktop as described above. Provision `OPENCAD_BRIDGE_URL` and `OPENCAD_BRIDGE_TOKEN` in the client environment, with `OPENCAD_BRIDGE_CA` for a private CA if necessary. Use an HTTPS endpoint for private network access or a verified encrypted tunnel with an explicitly configured loopback URL. Confirm the remote operator has reserved the desktop for the test. The following opt-in applies only to the command shown.

```sh
OPENCAD_TEST_BRIDGE=1 python scripts/verify_bridge.py
```

Without explicit opt-in, URL and token, the verifier exits with code 2 before any network call. Normal installation and CI do not invoke a live endpoint. The verifier opens a new session and submits the [shared bored plate](../examples/shared.json) at 50 and 60 mm lengths with stable per-plan request IDs. It validates the native checks, downloads each native part and STEP, checks SHA-256 per chunk and against the complete file manifests, then imports each STEP through OCCT. It requires a valid single solid. For this fixture, the largest spread among native read-back, independent CAD-IR and imported STEP measurements must be within 0.005 mm on each span and 0.01 mm³ in volume. Both artifact hashes must change after resizing. These checks address the witness part only.

Results go into a fresh `artifacts/bridge-verify/<run>/report.json` with UTC time, client platform, engine revision, plan and artifact hashes, measured values, tolerances, warnings count, elapsed times and cleanup status. The verifier excludes endpoints, tokens, session and job IDs, raw server messages and CAD metadata. Only a temporary STEP copy is needed. The verifier discards native binary chunks after hashing. Inspect any warnings and retain separate operator evidence of the Windows environment and product version. A successful response from a configured endpoint alone cannot establish its identity as a licensed installation.

Exit code 0 means the witness checks and lease cleanup passed. Code 1 indicates failure. A bounded retry uses the same submission key or last confirmed download offset after transient transport failures. On interruption the tool attempts to cancel the pending job and close its dedicated session. If closure is unconfirmed, check the service audit log and dedicated desktop. The lease expires after inactivity as explained above.

`python -m pytest -q tests/test_native_verify.py` uses **simulation** only. Test data is produced by OCCT and a synthetic native byte stream. The report is labeled `simulation`. These tests cover lost acknowledgments, digest mismatch, geometry mismatch, cancellation and credential exclusion without providing any live SOLIDWORKS evidence.
