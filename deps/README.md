# Dependencies & Environment Setup

KnowTyi is designed for zero-Docker local execution with optional container and agent integrations.

## Required

- Python 3.11 or 3.12 (with standard-library SQLite 3 + FTS5)
- `uv` package manager

## Optional

- `ffmpeg` for extended audio/video metadata and transcoding
- Docker & Docker Compose for containerized server deployment
- Antigravity App or CLI (`agentapi` / `ConversationService`) for multi-subsession agent workers
- Any OpenAI-compatible LLM API endpoint for optional direct synthesis (`KNOW_TYI_LLM_*`)

## Bootstrap

On Linux/macOS:

```bash
bash deps/bootstrap.sh
```

On Windows PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File deps/bootstrap.ps1
```

Copy `deps/.env.example` to `.env` if you want to customize runtime settings. Never commit `.env` or `deps/.env`.
