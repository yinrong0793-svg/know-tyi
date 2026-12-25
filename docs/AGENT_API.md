# Full-Permission Agent API & MCP Guide

KnowTyi is built so **any AI agent** — Antigravity, Claude Code, Codex CLI, OpenClaw, or custom Python/Node scripts — can discover and operate every knowledge-base capability with full permission.

## 1. Machine-Readable Discovery Endpoints

Point any agent at a running KnowTyi instance:

| Endpoint | Format | Purpose |
| --- | --- | --- |
| `GET /llms.txt` | Plain text | Concise agent quick-start guide & workflow cheat-sheet |
| `GET /api/v1/agent/manifest` | JSON | Full capability list, auth mode, MCP tool count, endpoints |
| `GET /openapi.json` | OpenAPI 3.1 | Complete typed request/response schema |
| `GET /docs` | Interactive UI | Swagger UI for manual inspection & testing |

## 2. Authentication & Security

- **Localhost default**: When `KNOW_TYI_API_TOKEN` is empty, all endpoints run in unrestricted full-permission mode on `127.0.0.1:8765`.
- **Network / remote deployment**: Set `KNOW_TYI_API_TOKEN=<strong-secret>`. All mutating, batch, and export endpoints accept either:
  - `Authorization: Bearer <token>`
  - `X-API-Key: <token>`
  - `?token=<token>` (useful for SSE streams or downloads)
- **Directory allowlist**: Optionally set `KNOW_TYI_IMPORT_ROOTS=/path/a,/path/b` to restrict `POST /api/v1/batches/directory` to approved directories.

## 3. Full-Permission MCP Server (22 Tools)

Add this snippet to your MCP client config:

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

Available MCP tools:

- **Collections**: `know_list_collections`, `know_create_collection`, `know_delete_collection`
- **Items & Ingestion**: `know_list_items`, `know_get_item`, `know_ingest_note`, `know_ingest_url`, `know_import_directory`, `know_update_item`, `know_delete_item`, `know_reindex_item`
- **Search & Grounded Q&A**: `know_search`, `know_ask`, `know_get_qa`
- **Task Queue & Human-in-the-Loop**: `know_list_tasks`, `know_claim_task`, `know_complete_task`, `know_fail_task`, `know_needs_human_task`, `know_resume_task`
- **Batches & Stats**: `know_list_batches`, `know_get_stats`

## 4. Common REST Examples

### Non-blocking giant directory bulk import

```bash
curl -X POST http://127.0.0.1:8765/api/v1/batches/directory \
  -H "Content-Type: application/json" \
  -d '{
    "directory_path": "/path/to/docs",
    "collection_id": "default",
    "recursive": true,
    "skip_duplicates": true,
    "link_mode": "reference",
    "tags": ["kb"]
  }'
```

### Bulk move or delete items

```bash
curl -X POST http://127.0.0.1:8765/api/v1/items/bulk-move \
  -H "Content-Type: application/json" \
  -d '{"item_ids": ["itm_1", "itm_2"], "collection_id": "col_abc"}'
```

### Full JSON export

```bash
curl -s "http://127.0.0.1:8765/api/v1/export?include_chunks=true" -o know_tyi_backup.json
```
