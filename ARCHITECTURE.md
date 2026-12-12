# Architecture

The Agent owns open-ended language and image interpretation. OpenCAD handles a bounded, replayable design plan. A single plan can contain a full ordered feature graph. The CLI and the MCP server dispatch the same jobs.

```text
agent / CLI
   ├── MCP SDK · stdio or authenticated loopback HTTP
   │     └── supervisor · bounded jobs · progress · cancellation
   │           └── disposable Python process
   │                 ├── CAD-IR validator → expression resolver → sketch solver
   │                 ├── CadQuery / OCP → exact shapes → joint and mate solve → checks
   │                 ├── SQLite revision log and atomic head change
   │                 └── export staging → STEP / BREP / drawings / viewer
   │                                  └── optional FreeCADCmd subprocess
   └── solidworks_bridge → fixed endpoint → job queue → STA process → licensed desktop
```

## Invariants

- The authoritative editable project is a versioned plan, parameter expressions, assumptions and checks. Output bodies use feature IDs, instance paths and library component names. No generated face index is stored. Selection by geometry, orientation, spatial extreme or proximity is resolved on every build. Missing or ambiguous single picks fail. Symmetric topology still needs a distinguishing rule.
- CAD-IR 1.0 and 1.1 use millimetres. Version 1.1 adds rigid-body mates and per-component material overrides. The assembly solver resolves references before applying the joint chain, then fits passive groups and reports residuals and local rank. Model properties use the units in the [API guide](docs/api.md). Display meshes, printed dimensions, reference-image estimates and sampled chords carry different accuracy limits.
- Computation happens outside the database write lock. A transaction checks the starting head, saves the plan, report and request binding, then switches the head together. A stale build loses the race and can be retried from a fresh revision. A named snapshot pins a revision. Undo changes the head to its parent. Replaying an old request returns its original revision without changing the current head. Rebuilding after undo creates a branch.
- An export rebuilds the selected revision and runs checks before writing. Each package has a private temporary directory and a unique final name on one filesystem. Rename publishes it as a unit. An export error leaves the accepted project intact. Cancellation racing an already committed operation can leave a completed revision. Query history or reuse the request ID before retrying.
- Only the Windows process owns COM. Authorization and fixed endpoint selection are independent from local HTTP access. Incompatible plans must fail translation. [Native limitations](docs/native.md) are part of the API contract. No commercial installation is required for the open engine.
- The optional solver protocol accepts a STEP path and study with SI quantities. No solver is registered or advertised. Do not infer stress, temperature, flow, bearing life or manufacturability from topology checks.

## Runtime and recovery

One worker per server is the default. Set `OPENCAD_JOBS=2` only on a host where two independent jobs are appropriate. OCCT's worker pool is limited to two for engine builds. Numeric library worker counts default to one in supervised processes. The default deadline is 300 seconds. `OPENCAD_TIMEOUT` accepts 1–1800 seconds. A terminated worker cannot corrupt MCP stdout. The parent removes its staging folder after cancellation. OS process isolation limits fault propagation and does not enforce a hard memory quota.

SQLite and export folders live under `OPENCAD_HOME`, defaulting to the user's private `.opencad` directory. For a shared Mac, select an operator-owned directory on the designated work SSD, keep the dependency cache there with `UV_CACHE_DIR`, and use an isolated account. Back up a closed database, plans and accepted packages to the backup volume. Never point live caches at the backup. For recovery restore the closed database into a fresh private directory or submit the saved plan through the CLI. Test a restore by comparing the manifest, checks and feature history.

The [benchmark](bench/README.md) records build, rebuild, interference, exchange, rendering and readback times separately. The MCP supervisor logs elapsed wall time per command. On the measured host, collision and minimum-distance queries on the planetary stage cost more than tessellation. Headless rendering uses a single-threaded CPU rasterizer. Interactive WebGL uses the browser's available acceleration.
