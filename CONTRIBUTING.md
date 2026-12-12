# Contributing

Start with the installation steps in the [README](README.md). Activate the repository virtual environment or use its Python executable. Use CPython 3.13 for release checks. The small command sequence below exercises the local gates.

```sh
python -m ruff check src scripts tests
python -m ruff format --check src scripts tests
python -m pytest -q -rs
python scripts/api_docs.py
python scripts/bench.py 'L1*'
uv audit --frozen
```

For an operation, add one allowlisted constructor, document argument and input order, state which backends reject it, and test positive, changed-parameter and invalid cases. Validate topology, intended dimensions and failure paths. Include a tolerance rationale. For a generator include independent analytic or geometric evidence for both builds. Preserve a failing example before correcting an implementation.

Keep [frozen cases](bench/cases) independent of ordinary test runs. Run `python scripts/freeze_cases.py` only when deliberately reviewing a design change. Review the case diff before updating measurements. Run `python scripts/bench.py --output artifacts/review` and inspect all evidence before using `python scripts/archive_bench.py artifacts/review`. Review generated artifacts for identifiers, notices and export restrictions.

For local release candidates, run `python scripts/release.py`. It checks style, runs tests, builds an sdist and wheel in a temporary directory, inspects archive members and writes checksums to `dist/`. It never uploads. Check wheel installation in a clean environment, verify the viewer assets, inspect the dependency audit, and obtain the [platform and live evidence](docs/coverage.md) before changing support claims. Real desktop tests are opt-in and must run separately from untrusted code.

Describe the engineering problem, reproduction steps, approach, numerical results, platform and remaining limitations in each proposed change. Keep patches small. Include attribution and license terms for any imported implementation. Submit original contributions under Apache-2.0.
