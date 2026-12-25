$ErrorActionPreference = "Stop"

if (-not (Get-Command uv -ErrorAction SilentlyContinue)) {
    Write-Error "uv is required. Install it from https://docs.astral.sh/uv/"
    exit 1
}

uv sync --extra dev
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

New-Item -ItemType Directory -Force -Path "data/blobs", "data/thumbs", "data/runtime" | Out-Null
Write-Host "KnowTyi environment ready. Run: uv run know-tyi serve"
