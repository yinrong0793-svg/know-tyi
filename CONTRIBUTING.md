# Contributing to KnowTyi

Contributions are welcome!

## Local Setup

```bash
uv sync --extra dev
uv run ruff check src tests
uv run pytest -v
```

## Guidelines

1. Keep the core zero-Docker and pure-Python wherever possible.
2. Never commit runtime data (`data/`), local session files, secrets, emails, phone numbers, or OS-specific absolute user paths.
3. Add pytest coverage for new extractors, search improvements, API endpoints, or agent integration contracts.
4. Keep UI changes clean, calm, and zero-CDN (`src/know_tyi/web/static/`).
