#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
if ! command -v uv >/dev/null 2>&1; then
  echo 'Install uv from https://docs.astral.sh/uv/ first.' >&2
  exit 1
fi
if [ ! -e .venv ]; then uv venv --python 3.13 .venv; fi
deps=$(mktemp)
trap 'rm -f "$deps"' EXIT
uv export --frozen --no-emit-project --extra dev > "$deps"
uv pip install --python .venv/bin/python --require-hashes -r "$deps"
uv pip install --python .venv/bin/python --no-deps -e .
.venv/bin/opencad doctor
printf 'MCP executable: %s/.venv/bin/opencad-mcp\n' "$PWD"
