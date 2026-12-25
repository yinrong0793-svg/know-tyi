#!/usr/bin/env bash
set -euo pipefail

if ! command -v uv >/dev/null 2>&1; then
  echo "uv is required. Install it from https://docs.astral.sh/uv/" >&2
  exit 1
fi

uv sync --extra dev
mkdir -p data/blobs data/thumbs data/runtime
echo "KnowTyi environment ready. Run: uv run know-tyi serve"
