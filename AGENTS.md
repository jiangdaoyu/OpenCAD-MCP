# Working in OpenCAD-MCP

- Use the local Git and authenticated gh CLI for the repository owner. Request permission before pushing or changing remote repositories. If GitHub authentication fails, ask the user to sign in through Safari OAuth. Never handle passwords, two-factor or recovery codes.
- If .codegraph/ exists at the repository root, use codegraph_explore or `codegraph explore` before other repository searches. Otherwise skip indexing.
- Keep secrets, proprietary files, customer geometry, private endpoints and machine paths out of version control. Preserve existing user work.
- Keep model operations declarative. Use semantic selectors, bounded numerical expressions, explicit units and per-case tolerances. Report capability differences. A successful render cannot establish CAD validity.
- Run `python -m pytest -q -rs` and `ruff check src scripts tests` in an isolated development environment. Refresh the schemas after API changes. Run affected CAD-Bench cases and inspect the independent measurements.
- Do not enable live commercial desktop integration or connect to a remote CAD service without the operator's explicit authorization. Keep offline simulation and live evidence separate.
- Respect host resource limits. Keep heavy caches and data on the designated work volume when available. Use a private storage root per operator.
