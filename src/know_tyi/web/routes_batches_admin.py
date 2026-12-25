"""Routes for non-blocking bulk import batches, full export, admin config, /agent/manifest, and /llms.txt."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import PlainTextResponse

from know_tyi import __version__
from know_tyi.config import Settings
from know_tyi.db import Database
from know_tyi.ingest.bulk import BulkImportService
from know_tyi.models import (
    BatchDirectoryRequest,
    BatchUploadFinalizeRequest,
    BatchUploadInitRequest,
    BatchUrlsRequest,
)
from know_tyi.web.deps import (
    get_app_settings,
    get_bulk_service,
    get_db,
    require_api_token,
)

router = APIRouter(tags=["batches-agent-admin"])


@router.get("/api/v1/batches")
def list_batches(
    limit: int = Query(default=30, ge=1, le=100),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    batches = db.list_batches(limit=limit)
    return {"batches": batches, "count": len(batches)}


@router.get("/api/v1/batches/{batch_id}")
def get_batch(batch_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    batch = db.get_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return {"batch": batch}


@router.post("/api/v1/batches/directory", dependencies=[Depends(require_api_token)])
async def start_directory_batch(
    payload: BatchDirectoryRequest,
    bulk: BulkImportService = Depends(get_bulk_service),
) -> dict[str, Any]:
    try:
        batch = bulk.start_directory_import(
            directory_path=payload.directory_path,
            collection_id=payload.collection_id,
            extensions=payload.extensions,
            recursive=payload.recursive,
            skip_duplicates=payload.skip_duplicates,
            link_mode=payload.link_mode,
            tags=payload.tags,
            max_file_mb=payload.max_file_mb,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch": batch}


@router.post("/api/v1/batches/urls", dependencies=[Depends(require_api_token)])
def start_urls_batch(
    payload: BatchUrlsRequest,
    bulk: BulkImportService = Depends(get_bulk_service),
) -> dict[str, Any]:
    try:
        batch = bulk.start_url_batch(
            urls=payload.urls,
            collection_id=payload.collection_id,
            capture_mode=payload.capture_mode,
            tags=payload.tags,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"batch": batch}


@router.post("/api/v1/batches/upload/init", dependencies=[Depends(require_api_token)])
def init_upload_batch(
    payload: BatchUploadInitRequest,
    bulk: BulkImportService = Depends(get_bulk_service),
) -> dict[str, Any]:
    batch = bulk.init_upload_batch(
        title=payload.title,
        collection_id=payload.collection_id,
        expected_files=payload.expected_files,
        tags=payload.tags,
    )
    return {"batch": batch}


@router.post("/api/v1/batches/{batch_id}/upload", dependencies=[Depends(require_api_token)])
async def upload_batch_files(
    batch_id: str,
    files: list[UploadFile] = File(...),
    skip_duplicates: bool = Form(default=True),
    bulk: BulkImportService = Depends(get_bulk_service),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    max_bytes = settings.max_upload_mb * 1024 * 1024
    uploaded = 0
    skipped = 0
    for upload in files:
        filename = Path(upload.filename or "upload.bin").name
        data = await upload.read()
        if len(data) > max_bytes:
            skipped += 1
            continue
        try:
            res = bulk.enqueue_uploaded_blob(
                batch_id=batch_id,
                filename=filename,
                content_type=upload.content_type,
                data=data,
                skip_duplicates=skip_duplicates,
            )
            if res.get("skipped"):
                skipped += 1
            else:
                uploaded += 1
        except ValueError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"batch_id": batch_id, "uploaded": uploaded, "skipped": skipped}


@router.post("/api/v1/batches/{batch_id}/finalize", dependencies=[Depends(require_api_token)])
def finalize_upload_batch(
    batch_id: str,
    payload: BatchUploadFinalizeRequest,
    bulk: BulkImportService = Depends(get_bulk_service),
) -> dict[str, Any]:
    batch = bulk.finalize_upload_batch(batch_id, total_count=payload.total_count)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return {"batch": batch}


@router.post("/api/v1/batches/{batch_id}/pause", dependencies=[Depends(require_api_token)])
def pause_batch(batch_id: str, bulk: BulkImportService = Depends(get_bulk_service)) -> dict[str, Any]:
    batch = bulk.pause_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return {"batch": batch}


@router.post("/api/v1/batches/{batch_id}/resume", dependencies=[Depends(require_api_token)])
def resume_batch(batch_id: str, bulk: BulkImportService = Depends(get_bulk_service)) -> dict[str, Any]:
    batch = bulk.resume_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return {"batch": batch}


@router.post("/api/v1/batches/{batch_id}/cancel", dependencies=[Depends(require_api_token)])
def cancel_batch(batch_id: str, bulk: BulkImportService = Depends(get_bulk_service)) -> dict[str, Any]:
    batch = bulk.cancel_batch(batch_id)
    if not batch:
        raise HTTPException(status_code=404, detail="Batch not found")
    return {"batch": batch}


@router.get("/api/v1/export", dependencies=[Depends(require_api_token)])
def export_knowledge(
    collection_id: str | None = Query(default=None),
    include_chunks: bool = Query(default=True),
    limit: int = Query(default=1000, ge=1, le=5000),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    collections = db.list_collections()
    items = db.list_items(collection_id=collection_id or None, limit=limit)
    exported_items: list[dict[str, Any]] = []
    for it in items:
        detail = db.get_item(it["id"], include_chunks=include_chunks)
        if detail:
            exported_items.append(detail)
    return {
        "schema_version": 1,
        "collections": collections,
        "items_count": len(exported_items),
        "items": exported_items,
    }


@router.get("/api/v1/admin/config")
def admin_config(db: Database = Depends(get_db), settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    stats = db.get_stats()
    return {
        "version": __version__,
        "api_base_url": settings.public_base_url,
        "auth_enabled": bool(settings.api_token.strip()),
        "auth_headers": ["Authorization: Bearer <token>", "X-API-Key: <token>", "?token=<token>"],
        "local_interactive_workers": settings.local_workers,
        "local_bulk_workers": settings.bulk_workers,
        "max_agent_sessions": settings.max_agent_sessions,
        "import_roots": [str(p) for p in settings.allowed_import_roots],
        "queues": {
            "interactive_queued": stats.get("interactive_queued", 0),
            "bulk_queued": stats.get("bulk_queued", 0),
            "batches_active": stats.get("batches_active", 0),
            "needs_human_count": stats.get("needs_human_count", 0),
        },
    }


@router.get("/api/v1/agent/manifest")
def agent_manifest(settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    base = settings.public_base_url
    return {
        "name": "KnowTyi",
        "version": __version__,
        "description": "Zero-Docker, agent-native multimodal knowledge base with full-permission REST API, MCP server, and dual-lane bulk import.",
        "api_base_url": base,
        "openapi_url": f"{base}/openapi.json",
        "docs_url": f"{base}/docs",
        "llms_txt_url": f"{base}/llms.txt",
        "auth": {
            "required": bool(settings.api_token.strip()),
            "mode": "bearer_or_x_api_key" if settings.api_token.strip() else "unrestricted_localhost",
            "headers": ["Authorization: Bearer <KNOW_TYI_API_TOKEN>", "X-API-Key: <KNOW_TYI_API_TOKEN>"],
        },
        "capabilities": {
            "collections": [
                "GET /api/v1/collections",
                "POST /api/v1/collections",
                "PATCH /api/v1/collections/{id}",
                "DELETE /api/v1/collections/{id}",
            ],
            "items": [
                "GET /api/v1/items",
                "POST /api/v1/items/upload",
                "POST /api/v1/items/url",
                "POST /api/v1/items/note",
                "GET /api/v1/items/{id}",
                "PATCH /api/v1/items/{id}",
                "DELETE /api/v1/items/{id}",
                "POST /api/v1/items/{id}/reindex",
                "GET /api/v1/items/{id}/chunks",
                "GET /api/v1/items/{id}/raw",
                "POST /api/v1/items/bulk-delete",
                "POST /api/v1/items/bulk-move",
                "POST /api/v1/items/bulk-reindex",
            ],
            "bulk_batches": [
                "GET /api/v1/batches",
                "GET /api/v1/batches/{id}",
                "POST /api/v1/batches/directory",
                "POST /api/v1/batches/urls",
                "POST /api/v1/batches/upload/init",
                "POST /api/v1/batches/{id}/upload",
                "POST /api/v1/batches/{id}/finalize",
                "POST /api/v1/batches/{id}/pause",
                "POST /api/v1/batches/{id}/resume",
                "POST /api/v1/batches/{id}/cancel",
            ],
            "search_and_qa": [
                "GET /api/v1/search?q=...",
                "POST /api/v1/qa",
                "GET /api/v1/qa",
                "GET /api/v1/qa/{id}",
            ],
            "tasks_and_workers": [
                "GET /api/v1/tasks",
                "POST /api/v1/tasks",
                "POST /api/v1/tasks/claim",
                "POST /api/v1/tasks/{id}/heartbeat",
                "POST /api/v1/tasks/{id}/complete",
                "POST /api/v1/tasks/{id}/fail",
                "POST /api/v1/tasks/{id}/needs-human",
                "POST /api/v1/tasks/{id}/resume",
                "POST /api/v1/tasks/{id}/retry",
                "POST /api/v1/tasks/{id}/cancel",
                "GET /api/v1/workers",
                "POST /api/v1/workers/register",
                "GET /api/v1/events/stream",
            ],
            "admin_and_export": [
                "GET /api/v1/health",
                "GET /api/v1/stats",
                "GET /api/v1/admin/config",
                "GET /api/v1/export",
                "GET /api/v1/integrations/antigravity/status",
            ],
        },
        "mcp": {
            "command": "know-tyi mcp",
            "tool_count": 22,
            "env": {"KNOW_TYI_API_URL": base, "KNOW_TYI_API_TOKEN": ""},
        },
    }


@router.get("/llms.txt", response_class=PlainTextResponse)
def llms_txt(settings: Settings = Depends(get_app_settings)) -> str:
    base = settings.public_base_url
    auth_note = (
        "API token is ENABLED. Pass `Authorization: Bearer <token>` or `X-API-Key: <token>` on mutating/export calls."
        if settings.api_token.strip()
        else "Localhost unrestricted mode (full permission). Set KNOW_TYI_API_TOKEN before exposing beyond localhost."
    )
    return f"""# KnowTyi — Full-Permission Agent Guide

Base URL: {base}
OpenAPI JSON: {base}/openapi.json
Interactive Docs: {base}/docs
Agent Manifest: {base}/api/v1/agent/manifest
Auth: {auth_note}

## Quick Workflows

- Search (CJK + EN hybrid): GET {base}/api/v1/search?q=<query>&limit=10
- Ask grounded question: POST {base}/api/v1/qa {{"question":"...","engine":"local|antigravity|auto"}}
- Create note/clip: POST {base}/api/v1/items/note {{"title":"...","content":"...","source_type":"note|clip","tags":[]}}
- Upload file/media: POST {base}/api/v1/items/upload (multipart form `files`)
- Ingest URL / auth link: POST {base}/api/v1/items/url {{"url":"https://...","capture_mode":"auto|public_http|agent_browser"}}
- Non-blocking bulk folder import: POST {base}/api/v1/batches/directory {{"directory_path":"/path/to/docs","link_mode":"reference","skip_duplicates":true}}
- Manage batches: POST {base}/api/v1/batches/{{batch_id}}/pause | /resume | /cancel
- Full collection CRUD: GET/POST /api/v1/collections, PATCH/DELETE /api/v1/collections/{{id}}
- Bulk item ops: POST /api/v1/items/bulk-move | /bulk-delete | /bulk-reindex
- Claim & execute agent tasks: POST /api/v1/tasks/claim -> POST /api/v1/tasks/{{id}}/complete | /fail | /needs-human
- Export KB JSON: GET {base}/api/v1/export?include_chunks=true
- SSE live stream: GET {base}/api/v1/events/stream

## MCP Server (22 Full-Permission Tools)

Run `uv run know-tyi mcp` over stdio with env `KNOW_TYI_API_URL={base}`.
"""
