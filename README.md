<div align="center">

<img src="docs/assets/hero-banner.svg" alt="KnowTyi Hero Banner" width="100%" />

<br />

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](pyproject.toml)
[![Zero Docker](https://img.shields.io/badge/Docker-Optional%20(Zero%20Required)-22C55E.svg)](#30-second-quickstart)
[![MCP Tools](https://img.shields.io/badge/MCP-22%20Full--Permission%20Tools-6366F1.svg)](docs/AGENT_API.md)
[![Tests](https://img.shields.io/badge/Tests-21%20passing-10B981.svg)](#development--tests)
[![CI](https://github.com/yinrong0793-svg/know-tyi/actions/workflows/ci.yml/badge.svg)](https://github.com/yinrong0793-svg/know-tyi/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/yinrong0793-svg/know-tyi?color=2563EB)](https://github.com/yinrong0793-svg/know-tyi/releases)

**English** | [简体中文](README.zh-CN.md) | [TODO / Honest Gaps](TODO.md) | [Agent API](docs/AGENT_API.md)

</div>

---

## What Is KnowTyi?

**KnowTyi is a zero-Docker, agent-native multimodal knowledge base (`< 80 MB` RAM) with non-blocking multi-worker bulk import, clickable verbatim provenance citations, and a full-permission REST / MCP / `/llms.txt` API for AI agents.**

Most self-hosted RAG platforms ship heavy Docker stacks (Elasticsearch, Postgres, Redis, MinIO, Celery) that swallow 8–16 GB of RAM and trap your data behind raw LLM API bills. KnowTyi runs on **Python 3.11 + SQLite WAL + FTS5** with zero Node.js build step, separates **interactive Q&A workers** from **bulk import workers**, and lets your existing AI coding agents (**Antigravity, Claude Code, Codex, MCP clients**) consume Q&A, multimodal parsing, and authenticated-link tasks concurrently.

---

## Why Developers Star KnowTyi

- **Zero-Docker, `< 80 MB` RAM Core**: Runs locally in 2 commands (`uv sync && uv run know-tyi serve`). No Postgres, Redis, SurrealDB, or Elasticsearch required. Optional Docker Compose included.
- **Non-Blocking Bulk Import for Giant Knowledge Bases**: Dedicated dual-lane `ProcessPoolExecutor` pools isolate **interactive Q&A & search** (`local-interactive-*`) from **bulk directory/folder/URL imports** (`local-bulk-*`). Zero-copy reference mode indexes gigabytes of files without duplicating blobs, skips duplicates via SHA-256, yields between slices, and supports Pause / Resume / Cancel.
- **Full-Permission Agent API (Bring Your Own Agent)**: Exposes `/llms.txt`, `/api/v1/agent/manifest`, OpenAPI 3.1 (`/docs`), atomic task leasing (`/api/v1/tasks/claim`), and **22 full-permission MCP tools** — plus native **Antigravity multi-subsession bridge & strict dev-session hook isolation**.
- **3-Tier Authenticated-Link Capture**: Detects HTTP 401/403, SSO redirects, and login forms so "Please sign in" garbage is never indexed. Escalates cleanly to `needs_human`, Agent browser capture, or a 1-click Bookmarklet / Snapshot paste.
- **CJK + English Hybrid Search & Verbatim Provenance**: Two-stage SQLite FTS5 (unigram/bigram CJK tokenizer) + L2 sparse vector cosine similarity fused with RRF (`k=60`). Every answer embeds clickable `[1]` chips that open the exact verbatim source excerpt and locator (`page:3`, `slide:2`, `sheet:Sales`, `section:1`).

---

## Visual Tour

| Grounded Q&A & Verbatim Provenance Drawer | Non-Blocking Multi-Worker Bulk Import |
| :---: | :---: |
| <img src="docs/assets/screenshot-qa-provenance.png" alt="Grounded Q&A with clickable citation provenance drawer" width="100%" /> | <img src="docs/assets/screenshot-bulk-import.png" alt="Bulk import with directory scan, folder upload, URL batch, and live progress" width="100%" /> |
| **Multimodal Library & Hybrid Search** | **Human-in-the-Loop Tasks & Agent Queue** |
| <img src="docs/assets/screenshot-library-media.png" alt="Knowledge library hybrid search and image preview drawer" width="100%" /> | <img src="docs/assets/screenshot-tasks-agent.png" alt="Tasks and Agent queue with pinned needs_human banner" width="100%" /> |

---

## Honest Comparison vs. Popular Alternatives

We value honesty over hype. Here is where KnowTyi wins today — and where mature platforms are still ahead (every gap links directly to [TODO.md](TODO.md)):

| Feature | **KnowTyi** | RAGFlow | Open Notebook | SurfSense | Open WebUI | Khoj |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Zero-Docker startup** | **Yes (`uv`)** | No (heavy compose) | Partial (SurrealDB) | No (Postgres+Redis) | Yes | Partial |
| **Dual-lane non-blocking bulk import** | **Yes (2 pools)** | Queue only | No | Celery | No | Sync job |
| **Full-permission Agent API + `/llms.txt` + MCP** | **Yes (22 tools)** | Partial API | REST | Partial | Tools/MCP | Partial |
| **Multi-subsession Antigravity bridge + dev hook isolation** | **Yes (native)** | No | No | No | No | No |
| **3-tier auth-link login-wall escalation** | **Yes** | No | No | Connectors | Basic URL | Basic |
| **CJK + EN hybrid search (zero model download)** | **Yes (built-in)** | Yes (ES/Infinity) | Needs embedding API | Needs embedding | Needs embedding | Needs embedding |
| **Dense semantic embeddings & reranker** | [TODO-02](TODO.md) | Yes | Yes | Yes | Yes | Yes |
| **Heavy layout OCR & Whisper A/V transcription** | [TODO-04](TODO.md) *(Agent-delegated)* | Yes (DeepDoc) | Yes | Yes (Docling) | Whisper | Basic |
| **Multi-user RBAC & OIDC** | [TODO-10](TODO.md) *(Optional token)* | Yes | Basic | Yes | Yes | Basic |
| **Chrome/Edge MV3 clipper extension** | [TODO-06](TODO.md) *(Bookmarklet today)* | No | No | Yes | No | Yes |

---

## Architecture

```mermaid
flowchart LR
    UI["Calm Clarity Web UI (Zero CDN)"] -->|REST + Debounced SSE| API["FastAPI Server"]
    Agents["Any AI Agent / MCP / CLI"] -->|"/llms.txt · REST · 22 MCP Tools"| API
    Clip["Bookmarklet / Snapshot"] -->|POST /items/note| API
    API --> DB["SQLite WAL + FTS5 + Sparse Vectors"]
    API --> Bus["EventBus (SSE)"]
    API --> IPool["Interactive Pool (QA / Single Upload)"]
    API --> BPool["Bulk Pool (Giant Dir / Folder / URLs)"]
    IPool --> DB
    BPool --> DB
    Bus -->|"task.created"| Bridge["Antigravity Bridge / Sidecar"]
    Bridge -->|"Concurrent Sub-Sessions"| Work["know-tyi-work [task]"]
    Work -->|"/complete or /needs-human"| API
    Dev["know-dev Dev Session"] -. "Hook Pass-Through {}" .-> Hook[".agents/hooks.json"]
```

---

## 30-Second Quickstart

### Option A: Local Zero-Docker (`uv`, Recommended)

```bash
git clone https://github.com/yinrong0793-svg/know-tyi.git
cd know-tyi
uv sync --dev
uv run know-tyi serve --host 127.0.0.1 --port 8765 --local-workers 2 --bulk-workers 3
```

Open **`http://127.0.0.1:8765`**.

### Option B: Docker Compose

```bash
docker compose up -d --build
```

### Connect Antigravity (Multi-Subsession + Isolated Hooks)

```bash
# 1. Create/register know-tyi-work coordinator and isolate know-dev
uv run know-tyi antigravity setup-sessions

# 2. Run the concurrent multi-subsession bridge
uv run know-tyi bridge --api-url http://127.0.0.1:8765 --max-sessions 3
```

### Connect Any MCP Client (22 Full-Permission Tools)

```json
{
  "mcpServers": {
    "know-tyi": {
      "command": "uv",
      "args": ["run", "--directory", "/path/to/know-tyi", "know-tyi", "mcp"],
      "env": {
        "KNOW_TYI_API_URL": "http://127.0.0.1:8765",
        "KNOW_TYI_API_TOKEN": ""
      }
    }
  }
}
```

See [docs/AGENT_API.md](docs/AGENT_API.md) for `/llms.txt`, `X-API-Key` / `Bearer` token auth, bulk import API, and export endpoints.

---

## Key Documentation

- [docs/AGENT_API.md](docs/AGENT_API.md) — Full-permission REST API, `/llms.txt`, manifest & 22 MCP tools
- [docs/TECH_SELECTION.md](docs/TECH_SELECTION.md) — Benchmark vs. 10 open-source knowledge bases & architecture rationale
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) — Dual-lane queues, SQLite WAL leasing & CJK hybrid search
- [docs/ANTIGRAVITY_INTEGRATION.md](docs/ANTIGRAVITY_INTEGRATION.md) — Hooks, Sidecar, Bridge & `know-dev` isolation
- [TODO.md](TODO.md) — Transparent gap audit vs. competitors & prioritized P0/P1/P2 roadmap
- [deps/README.md](deps/README.md) — Cross-platform bootstrap scripts & environment template

---

## Development & Tests

```bash
uv run ruff check src tests
uv run pytest -v
```

Contributions are welcome — pick any open item from [TODO.md](TODO.md) and open a PR! See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT License](LICENSE)
