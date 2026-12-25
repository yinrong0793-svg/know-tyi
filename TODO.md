# KnowTyi TODO — Competitor Gap Audit & Development Roadmap

This backlog tracks concrete gaps between **KnowTyi `v0.1.0`** and leading open-source knowledge bases (`RAGFlow`, `Open Notebook`, `SurfSense`, `Open WebUI`, `Onyx`, `WeKnora`, `Khoj`, `Karakeep`).

Every item is honest, scoped, and ready to implement one by one.

## Already Shipped in `v0.1.0`

- [x] Zero-Docker Python 3.11 + SQLite WAL + FTS5 core with `< 80 MB` RAM footprint
- [x] Dual-lane non-blocking `ProcessPoolExecutor` bulk import (zero-copy reference mode, SHA-256 dedup, chunked folder upload, URL batch, Pause/Resume/Cancel)
- [x] Full-permission Agent API: `/llms.txt`, `/api/v1/agent/manifest`, OpenAPI 3.1, optional `Bearer` / `X-API-Key` auth, full collection & bulk item CRUD, JSON export
- [x] 22-tool stdio MCP server + Antigravity multi-subsession bridge + strict `know-dev` hook isolation
- [x] CJK + English hybrid retrieval with RRF fusion and clickable verbatim provenance drawer
- [x] 3-tier authenticated-link capture (login-wall detection -> `needs_human` -> Agent browser / Bookmarklet / snapshot paste)

---

## P0 — High-Impact Adoption & Core Retrieval Quality

- [ ] **TODO-01: Full Bilingual Web UI (`EN / 中文` i18n + Auto-Locale Detection)**
  - *Competitor Benchmark*: Open Notebook, Open WebUI, SurfSense ship English-first or bilingual UIs.
  - *Current Gap*: `index.html` and `app.js` labels are currently Chinese-only, limiting global GitHub adoption.
  - *Implementation Plan*: Add lightweight zero-dependency `i18n.js` dictionary (`en` / `zh-CN`), auto-detect `navigator.language`, add header toggle persisting to `localStorage`.
  - *Acceptance Criteria*: Switching `EN ↔ 中文` updates 100% of navigation, forms, badges, and drawers with zero page reload.

- [ ] **TODO-02: Pluggable Dense Semantic Embeddings & Cross-Encoder / LLM Reranker**
  - *Competitor Benchmark*: RAGFlow, SurfSense, QAnything combine lexical BM25 with neural embeddings + reranking.
  - *Current Gap*: Local retrieval uses sparse TF-IDF bigrams + FTS5 BM25 — fast and zero-download, but weak on synonyms and cross-lingual (`zh <-> en`) paraphrases.
  - *Implementation Plan*: Add `EmbeddingProvider` interface supporting Ollama, Gemini, OpenAI-compatible APIs, and optional `fastembed` ONNX (`sqlite-vec` or binary float32 cosine index), plus optional reranker stage.
  - *Acceptance Criteria*: Config flag `KNOW_TYI_EMBED_BACKEND=local|openai|ollama|gemini` seamlessly upgrades search recall while keeping `local` zero-config default.

- [ ] **TODO-03: Multi-Turn Streaming Q&A (SSE Tokens) & Per-Document Scope Picker**
  - *Competitor Benchmark*: Open Notebook / NotebookLM and Open WebUI support conversational follow-ups and selecting exact source checkboxes.
  - *Current Gap*: Current Q&A runs single-turn tasks filtered only by collection.
  - *Implementation Plan*: Add `qa_threads` / `qa_messages`, token streaming over SSE for `llm_api` engine, and a clean source-scope multi-select drawer in `问答工作台`.
  - *Acceptance Criteria*: Users can ask follow-up questions restricted to 1–N selected files and watch streamed tokens with live `[N]` citations.

- [ ] **TODO-04: Optional Local OCR (`RapidOCR` / `Docling`), Whisper A/V Transcription & YouTube/Bilibili Subtitles**
  - *Competitor Benchmark*: RAGFlow (`DeepDoc`), SurfSense (`Docling`), Open Notebook (Whisper + YouTube transcripts).
  - *Current Gap*: Scanned PDFs, images, and audio/video rely on Agent `media_analyze` delegation when no local OCR/ASR extras are installed.
  - *Implementation Plan*: Add optional extras `uv sync --extra ocr`, `--extra audio`, and subtitle fetcher for YouTube/Bilibili URLs feeding timestamped `time:MM:SS` chunks into the bulk/local pools.
  - *Acceptance Criteria*: Scanned PDFs and short WAV/MP4 files automatically gain searchable text/timestamps without external API calls when extras are enabled.

---

## P1 — Knowledge Management & Capture Velocity

- [ ] **TODO-05: Complete Web UI Management (Collection CRUD, In-Drawer Editor & Batch Selection)**
  - *Competitor Benchmark*: Open Notebook, Khoj, Karakeep expose full GUI curation.
  - *Current Gap*: Backend API already supports `PATCH/DELETE /collections/{id}`, `bulk-move`, `bulk-delete`, and `bulk-reindex`, but the Web UI only exposes single-item delete/reindex.
  - *Implementation Plan*: Add collection manager modal, in-drawer title/tag/Markdown editor, and multi-select toolbar on `知识库`.
  - *Acceptance Criteria*: Users can create/rename/delete collections, edit tags/content inline, and batch-move/delete items without calling curl.

- [ ] **TODO-06: Chrome / Edge MV3 Browser Clipper Extension**
  - *Competitor Benchmark*: Karakeep and SurfSense offer native browser extensions.
  - *Current Gap*: Current Bookmarklet works on most pages but is blocked by strict CSP headers on sites like GitHub, Notion, or corporate SSO apps.
  - *Implementation Plan*: Ship a minimal open-source `extensions/chrome-clipper/` MV3 extension (Readability extraction + current selection + authenticated cookie-free DOM snapshot POST to `/api/v1/items/note`).
  - *Acceptance Criteria*: One-click clip succeeds on strict-CSP pages with tags and collection picker.

- [ ] **TODO-07: Incremental External Connectors (Folder Watch, Obsidian Vault, GitHub Repo Sync, RSS/Atom)**
  - *Competitor Benchmark*: Onyx, SurfSense, Khoj, and Open WebUI (`oikb`) continuously sync external sources.
  - *Current Gap*: Bulk directory import is on-demand rather than scheduled/watched.
  - *Implementation Plan*: Add `sources` table + background sync scheduler supporting local folder watching (`watchfiles`), Obsidian Vault frontmatter/wikilinks, GitHub repo webhook/poll sync, and RSS/Atom feeds.
  - *Acceptance Criteria*: Editing a Markdown file in a watched folder automatically reindexes only the changed file within seconds.

- [ ] **TODO-08: Rich Document Viewer & Highlighted Passage Jump (PDF.js / Markdown Anchors)**
  - *Competitor Benchmark*: RAGFlow highlights exact bounding boxes inside source PDFs.
  - *Current Gap*: Provenance Drawer displays verbatim chunk text and download link rather than jumping straight to the highlighted page/anchor.
  - *Implementation Plan*: Add optional local PDF.js viewer page-jump (`#page=N`) and Markdown rendered view with highlighted target excerpt inside the Provenance Drawer.
  - *Acceptance Criteria*: Clicking `[2]` on a PDF answer opens the document directly at page 2 with the cited snippet highlighted.

---

## P2 — Ecosystem, Security & Synthesis Studio

- [ ] **TODO-09: Turnkey Bridges for Claude Code CLI, Codex CLI & Outgoing Push Webhooks**
  - *Competitor Benchmark*: Ecosystem growth multiplier beyond Antigravity.
  - *Current Gap*: Generic agents work via REST / MCP / `/llms.txt`, but only Antigravity has a turnkey auto-spawning bridge daemon.
  - *Implementation Plan*: Add `know-tyi bridge --runner claude|codex|command` and signed outgoing webhooks (`task.created`, `item.ready`, `batch.completed`) for n8n/Zapier/Slack/Feishu.
  - *Acceptance Criteria*: Any CLI coding agent or n8n workflow can consume KnowTyi tasks automatically with zero glue code.

- [ ] **TODO-10: Encrypted Credential Vault & Optional Multi-User Auth / Workspace RBAC**
  - *Competitor Benchmark*: Open WebUI and Onyx offer multi-user accounts and encrypted connector credentials.
  - *Current Gap*: Single-token auth (`KNOW_TYI_API_TOKEN`) works for single-owner instances; custom URL headers are not persisted encrypted for scheduled re-crawls.
  - *Implementation Plan*: Add optional Fernet/AES credential vault (key from env/OS keyring) and opt-in multi-user JWT + role permissions (`admin`/`editor`/`reader`) preserving zero-auth localhost default.
  - *Acceptance Criteria*: Teams can safely self-host KnowTyi behind reverse proxies with per-workspace isolation.

- [ ] **TODO-11: Synthesis Studio & Knowledge Graph (Auto-Tags, Backlinks, Briefings, Mind Maps)**
  - *Competitor Benchmark*: Open Notebook (podcasts/study guides), WeKnora (self-maintaining wiki).
  - *Current Gap*: Focus is currently on retrieval & Q&A rather than cross-document synthesis artifacts.
  - *Implementation Plan*: Add agent task templates for auto-tagging, entity backlink graph, executive briefings, FAQ sheets, and Mermaid mind-maps stored back as linked notes.
  - *Acceptance Criteria*: One click generates a cited briefing or wiki page summarizing an entire collection.

- [ ] **TODO-12: Portable Export & Automated Backup (Obsidian Markdown + YAML + SQLite Snapshot)**
  - *Competitor Benchmark*: Local-first PKM guarantee (zero lock-in).
  - *Current Gap*: `GET /api/v1/export` produces full JSON; lacks Obsidian-ready ZIP export and scheduled SQLite WAL backup rotation.
  - *Implementation Plan*: Add `GET /api/v1/export?format=markdown-zip` (YAML frontmatter + assets) and `know-tyi backup` CLI command using SQLite Online Backup API.
  - *Acceptance Criteria*: Users can export their entire knowledge base into a clean Obsidian vault or restore from a single snapshot file.
