# Headless platform qualification

The acceptance matrix covers native CPython 3.13 on macOS ARM64, Windows x64 and Linux x64. A local archive describes **one actual run**. A three-platform result requires three separately collected archives and a successful comparison. The workflow definition, a dependency resolution for another target or passing simulated COM tests provide no evidence of a licensed SOLIDWORKS session. Keep that operator-controlled acceptance separate.

## Collect one host

The [first successful comparison](https://github.com/jiangdaoyu/OpenCAD-MCP/actions/runs/49013335246) used commit `b07d8b7` and 15 cases per host. For later revisions, use that revision's workflow and scripts to verify its archives. The inspection CSV became a required wheel output in 0.1.0a4.

Use a Git checkout and a fresh output directory. Install `uv` and 64-bit CPython 3.13 first. Run the commands from the repository root with the same checkout and environment. Leave live commercial desktop integration disabled. Keep any local FreeCAD and WebKit test settings unchanged until collection finishes.

On macOS or Linux use the POSIX installer. Select the appropriate label for the actual host. The script reads the platform from the interpreter. The label only constrains the expected measurement.

```sh
set -eu
sh scripts/install.sh
host=macos-arm64  # use linux-x64 on Linux
run=artifacts/qualification
py=.venv/bin/python
"$py" scripts/qualify.py start --run "$run"
PYTEST_ADDOPTS="--junitxml=$run/pytest.xml" "$py" scripts/release.py
"$py" scripts/mcp_linkage.py --output "$run/linkage"
"$py" scripts/bench.py --output "$run/bench"
"$py" scripts/qualify.py collect --run "$run" --platform "$host"
```

On Windows run PowerShell 7.3 or later. The Windows installer includes the native dependencies. No commercial desktop runs in this workflow.

```powershell
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
./scripts/install.ps1 -Native
$run = "artifacts/qualification"
$py = ".venv/Scripts/python.exe"
& $py scripts/qualify.py start --run $run
$prior = $env:PYTEST_ADDOPTS
try {
    $env:PYTEST_ADDOPTS = "--junitxml=$run/pytest.xml"
    & $py scripts/release.py
} finally { $env:PYTEST_ADDOPTS = $prior }
& $py scripts/mcp_linkage.py --output "$run/linkage"
& $py scripts/bench.py --output "$run/bench"
& $py scripts/qualify.py collect --run $run --platform windows-x64
```

The installer needs access to the locked dependencies or an existing package cache. The wheel probe runs offline, so preserve the same `uv` cache and package index selection. If a dependency is unavailable, restore the cache through the installer. A change to the interpreter, locked package set, source or Git commit calls for a fresh run. Leave `dist` untouched between the release build and collection.

## Contents of one archive

Only `<run>/<platform>.zip` is intended for sharing. Keep the rest of the run private. The raw XML can contain a local hostname, paths and test logs. The project store also contains local state.

| Member | Evidence and validation |
| --- | --- |
| `environment.json` | Measured OS, processor architecture, interpreter bitness and version, installed distribution names and versions scoped to the lock, Git revision, source digest, dirty flag and run times. The verifier evaluates locked runtime and development requirements with the measured platform markers, adding native requirements on Windows. |
| `pytest.json` | Total, passed count, actual skipped test identifiers and their JUnit reason strings, elapsed time, test inventory digest and digest of the original XML. A second collection enumerates the full suite without running it. Filtered or duplicate tests, failures, errors, unexpected skips and desktop execution outside scope fail the check. |
| `roundtrip.json` | The MCP client's 14 stdio calls on the supplied four-bar example. The verifier checks fault detection, the span repair, two revisions, five prescribed poses against analytical centers, constraint rank, dimensions, interference, motion and four calibrated views. Collection checks the actual exported file hashes against the recorded manifests. The MCP project store and viewer remain local. |
| `bench/<case>/` | All 15 original case directories, including the exact frozen input, evidence, checksums, STEP, BREP, generated engineering views, plans and both geometry reports. The archive verifier checks completion, all file hashes, plans and tolerances, independent measurements, changed geometry, motion where required, collision results and exchange readback errors. |
| `wheel.json` and `wheel/` | The wheel name, release SHA-256, installed version, doctor measurements and actual outputs of the four-bar CLI build. The probe verifies the wheel against `dist/SHA256SUMS` and the checkout's Python sources, creates a temporary environment, installs hashed runtime requirements and the wheel, runs `uv pip check` and checks where the module was imported. It measures a 125 mm³ cube and validates the four-solid assembly, including volume and the digests of STEP, BREP and the [inspection CSV](inspection.md). It verifies the assembly height and coupler length in this CSV against the measured report and their 0.001 mm tolerances. |
| `sha256.json` | Digests of every other member. Extra, missing, duplicate and damaged entries prevent acceptance. |

The source digest covers `src`, `scripts`, `tests`, `examples`, `bench/cases`, `.github/workflows/ci.yml`, `pyproject.toml` and `uv.lock`. It includes tracked and non-ignored new files in those paths. Text CRLF is normalized to LF for the digest. The dirty flag covers the same paths. Machine paths, untracked filenames and repository URLs are absent from this record. The commit must stay fixed even during a dirty local run. Use a clean commit for a shared release comparison.

## Compare three hosts

Place exactly `macos-arm64.zip`, `windows-x64.zip` and `linux-x64.zip` in `artifacts/platforms`. Run the comparison in the corresponding checkout with the installed development dependencies and a new output filename.

```sh
uv run --no-sync python scripts/qualify.py aggregate \
  --input artifacts/platforms --output artifacts/comparison.json
```

Append `--markdown artifacts/comparison.md` for a compact table of host test counts, MCP samples, benchmark durations and the largest coordinate and relative volume spreads across both design states. Use fresh paths for both output files. CI places this table in the Actions job summary and includes both files in the `headless-comparison` artifact. The comparison rejects an uncommitted source tree.

The comparison checks all archives again, including their host identities, dependency versions, current checkout and complete suite fingerprint. Identical raw XML, MCP transcripts or timed case records across platforms cause rejection. Wheel digests may match for reproducible builds. The comparison checks equal solid counts and independent check names at each design state. For each base and edited model, the largest volume difference divided by the smallest volume must stay within the case's exchange volume budget. The largest spread of any centroid or bounding box coordinate must fit the first dimensional check's tolerance in millimetres. The JSON includes per-host timings, skips, measured values, archive hashes and these spreads.

[The acceptance workflow](../.github/workflows/ci.yml) runs the platform installers, builds and collects in each matrix job, then downloads the three successful artifacts in a separate comparison job. The jobs have read-only repository permissions. Sharing excludes raw logs, JUnit files, local stores, live desktops, credentials and unrelated artifacts. All images in the archives come from the supplied CAD-Bench models.

File hashes and freshness checks detect accidental edits, stale inputs and ordinary replay. They do not authenticate the producer or attest hardware. Verify the workflow run and revision through a trusted channel. The comparison reads the recorded measurements and hashes, without executing uploaded wheels or reopening geometry on a different kernel.
