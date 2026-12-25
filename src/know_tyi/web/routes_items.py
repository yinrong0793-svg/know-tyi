"""REST routes for collections, knowledge items, uploads, URLs, notes, and HTTP Range streaming."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from know_tyi.config import Settings
from know_tyi.db import Database
from know_tyi.ingest.chunker import Section, make_summary, split_sections_into_chunks
from know_tyi.ingest.media import classify_media, parse_range_header, save_blob_bytes
from know_tyi.ingest.urls import validate_http_url
from know_tyi.models import (
    BulkItemIdsRequest,
    BulkItemMoveRequest,
    CollectionCreate,
    CollectionPatch,
    ItemPatch,
    NoteCreate,
    UrlIngestRequest,
)
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.web.deps import (
    get_app_settings,
    get_db,
    get_event_bus,
    get_task_manager,
    require_api_token,
)

router = APIRouter(prefix="/api/v1", tags=["items"])


def _parse_tags(raw: str) -> list[str]:
    if not raw.strip():
        return []
    return [t.strip() for t in raw.replace("，", ",").split(",") if t.strip()][:20]


@router.get("/collections")
def list_collections(db: Database = Depends(get_db)) -> dict[str, Any]:
    return {"collections": db.list_collections()}


@router.post("/collections", dependencies=[Depends(require_api_token)])
def create_collection(payload: CollectionCreate, db: Database = Depends(get_db)) -> dict[str, Any]:
    return {"collection": db.create_collection(payload.name, payload.description)}


@router.patch("/collections/{collection_id}", dependencies=[Depends(require_api_token)])
def update_collection(
    collection_id: str,
    payload: CollectionPatch,
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    updated = db.update_collection(collection_id, name=payload.name, description=payload.description)
    if not updated:
        raise HTTPException(status_code=404, detail="Collection not found")
    return {"collection": updated}


@router.delete("/collections/{collection_id}", dependencies=[Depends(require_api_token)])
def delete_collection(collection_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    try:
        deleted = db.delete_collection(collection_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Collection not found")
    return {"deleted": True, "id": collection_id}


@router.get("/items")
def list_items(
    q: str = Query(default=""),
    collection_id: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    media_kind: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=60, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    items = db.list_items(
        q=q,
        collection_id=collection_id or None,
        source_type=source_type or None,
        media_kind=media_kind or None,
        status=status or None,
        limit=limit,
        offset=offset,
    )
    total = db.count_items(
        q=q,
        collection_id=collection_id or None,
        source_type=source_type or None,
        media_kind=media_kind or None,
        status=status or None,
    )
    return {"items": items, "count": len(items), "total": total}


@router.post("/items/bulk-delete", dependencies=[Depends(require_api_token)])
def bulk_delete_items(
    payload: BulkItemIdsRequest,
    db: Database = Depends(get_db),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    deleted = db.bulk_delete_items(payload.item_ids)
    events.publish("item.deleted", {"ids": payload.item_ids, "count": deleted})
    return {"deleted_count": deleted}


@router.post("/items/bulk-move", dependencies=[Depends(require_api_token)])
def bulk_move_items(
    payload: BulkItemMoveRequest,
    db: Database = Depends(get_db),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    try:
        moved = db.bulk_move_items(payload.item_ids, payload.collection_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    events.publish("item.updated", {"moved_count": moved, "collection_id": payload.collection_id})
    return {"moved_count": moved, "collection_id": payload.collection_id}


@router.post("/items/bulk-reindex", dependencies=[Depends(require_api_token)])
def bulk_reindex_items(
    payload: BulkItemIdsRequest,
    db: Database = Depends(get_db),
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    queued = 0
    for iid in dict.fromkeys(payload.item_ids):
        if db.get_item_row(iid):
            tasks.enqueue(task_type="reindex", execution_target="local", priority=7, item_id=iid)
            queued += 1
    return {"queued_count": queued}


@router.post("/items/upload", dependencies=[Depends(require_api_token)])
async def upload_items(
    files: list[UploadFile] = File(...),
    collection_id: str = Form(default="default"),
    tags: str = Form(default=""),
    db: Database = Depends(get_db),
    tasks: TaskManager = Depends(get_task_manager),
    events: EventBus = Depends(get_event_bus),
    settings: Settings = Depends(get_app_settings),
) -> dict[str, Any]:
    tag_list = _parse_tags(tags)
    max_bytes = settings.max_upload_mb * 1024 * 1024
    created_items: list[dict[str, Any]] = []
    created_tasks: list[dict[str, Any]] = []

    for upload in files:
        filename = Path(upload.filename or "upload.bin").name
        data = await upload.read()
        if len(data) > max_bytes:
            raise HTTPException(status_code=413, detail=f"{filename} exceeds max size {settings.max_upload_mb}MB")
        source_type, media_kind, mime_type = classify_media(filename, upload.content_type)
        blob_path, sha256, byte_size = save_blob_bytes(settings.blobs_dir, filename, data)
        title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename

        item = db.create_item(
            title=title,
            source_type=source_type,
            media_kind=media_kind,
            collection_id=collection_id,
            mime_type=mime_type,
            source_uri=filename,
            blob_path=str(blob_path),
            blob_sha256=sha256,
            byte_size=byte_size,
            capture_mode="upload",
            status="pending",
            tags=tag_list,
            metadata={"filename": filename},
        )
        task = tasks.enqueue(
            task_type="ingest_file",
            execution_target="local",
            priority=4,
            item_id=item["id"],
            payload={
                "file_path": str(blob_path),
                "filename": filename,
                "mime_type": mime_type,
                "sha256": sha256,
            },
        )
        events.publish("item.updated", item)
        created_items.append(item)
        created_tasks.append(task)

    return {"items": created_items, "tasks": created_tasks}


@router.post("/items/url", dependencies=[Depends(require_api_token)])
def ingest_url(
    payload: UrlIngestRequest,
    db: Database = Depends(get_db),
    tasks: TaskManager = Depends(get_task_manager),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    try:
        clean_url = validate_http_url(payload.url)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    is_agent_browser = payload.capture_mode == "agent_browser"
    source_type = "auth_url" if is_agent_browser or bool(payload.custom_headers) else "url"
    title = payload.title.strip() or clean_url
    meta = {"notes": payload.notes} if payload.notes else {}
    if payload.custom_headers:
        # Never expose raw auth header values in item metadata API responses
        meta["has_custom_headers"] = True
        meta["custom_header_keys"] = list(payload.custom_headers.keys())

    item = db.create_item(
        title=title,
        source_type=source_type,
        media_kind="webpage",
        collection_id=payload.collection_id,
        mime_type="text/html",
        source_uri=clean_url,
        capture_mode=payload.capture_mode,
        status="pending",
        tags=payload.tags,
        metadata=meta,
    )
    target = "agent" if is_agent_browser else "local"
    task = tasks.enqueue(
        task_type="ingest_url",
        execution_target=target,
        priority=4 if not is_agent_browser else 5,
        item_id=item["id"],
        payload={
            "url": clean_url,
            "capture_mode": payload.capture_mode,
            "custom_headers": payload.custom_headers,
            "notes": payload.notes,
        },
    )
    events.publish("item.updated", item)
    return {"item": item, "task": task}


@router.post("/items/note", dependencies=[Depends(require_api_token)])
def create_note(
    payload: NoteCreate,
    db: Database = Depends(get_db),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    content = payload.content.strip()
    locator = f"url:{payload.source_uri[:48]}" if payload.source_uri else "note:1"
    sections = [Section(heading=payload.title, locator=locator, text=content)]
    chunks = split_sections_into_chunks(sections)
    item = db.create_item(
        title=payload.title,
        source_type=payload.source_type,
        media_kind="webpage" if payload.source_type == "clip" else "text",
        collection_id=payload.collection_id,
        mime_type="text/markdown",
        source_uri=payload.source_uri,
        capture_mode="snapshot" if payload.source_type == "clip" else "manual",
        status="ready",
        summary=make_summary(content),
        tags=payload.tags,
        metadata=payload.metadata,
        raw_text=content,
    )
    db.replace_item_chunks(item["id"], item["title"], chunks)
    refreshed = db.get_item(item["id"], include_chunks=True)
    if refreshed:
        events.publish("item.updated", refreshed)
    return {"item": refreshed}


@router.get("/items/{item_id}")
def get_item(item_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    item = db.get_item(item_id, include_chunks=True)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return {"item": item}


@router.patch("/items/{item_id}", dependencies=[Depends(require_api_token)])
def update_item(
    item_id: str,
    payload: ItemPatch,
    db: Database = Depends(get_db),
    tasks: TaskManager = Depends(get_task_manager),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    existing = db.get_item_row(item_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Item not found")
    fields: dict[str, Any] = {}
    if payload.title is not None:
        fields["title"] = payload.title.strip()
    if payload.collection_id is not None:
        fields["collection_id"] = payload.collection_id
    if payload.tags is not None:
        fields["tags"] = payload.tags
    if payload.summary is not None:
        fields["summary"] = payload.summary
    if payload.raw_text is not None:
        fields["raw_text"] = payload.raw_text
        if payload.summary is None:
            fields["summary"] = make_summary(payload.raw_text)
        title = fields.get("title", existing["title"])
        chunks = split_sections_into_chunks([Section(heading=title, locator="section:1", text=payload.raw_text)])
        db.replace_item_chunks(item_id, title, chunks)
        fields["status"] = "ready"

    updated = db.update_item(item_id, **fields)
    if payload.reindex:
        tasks.enqueue(task_type="reindex", execution_target="local", priority=5, item_id=item_id)
    if updated:
        events.publish("item.updated", updated)
    return {"item": db.get_item(item_id, include_chunks=True)}


@router.delete("/items/{item_id}", dependencies=[Depends(require_api_token)])
def delete_item(
    item_id: str,
    db: Database = Depends(get_db),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    deleted = db.delete_item(item_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Item not found")
    events.publish("item.deleted", {"id": item_id})
    return {"deleted": True, "id": item_id}


@router.post("/items/{item_id}/reindex", dependencies=[Depends(require_api_token)])
def reindex_item(
    item_id: str,
    db: Database = Depends(get_db),
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    if not db.get_item_row(item_id):
        raise HTTPException(status_code=404, detail="Item not found")
    task = tasks.enqueue(task_type="reindex", execution_target="local", priority=5, item_id=item_id)
    return {"task": task}


@router.get("/items/{item_id}/chunks")
def get_item_chunks(item_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    if not db.get_item_row(item_id):
        raise HTTPException(status_code=404, detail="Item not found")
    return {"chunks": db.list_chunks(item_id)}


@router.get("/items/{item_id}/raw")
def stream_item_raw(
    item_id: str,
    request: Request,
    db: Database = Depends(get_db),
):
    row = db.get_item_row(item_id)
    if not row or not row["blob_path"]:
        raise HTTPException(status_code=404, detail="Blob not found")
    path = Path(row["blob_path"])
    if not path.exists():
        raise HTTPException(status_code=404, detail="Blob file missing on disk")

    file_size = path.stat().st_size
    media_type = row["mime_type"] or "application/octet-stream"
    range_header = request.headers.get("range")
    parsed_range = parse_range_header(range_header, file_size)

    if parsed_range is None:
        return FileResponse(path, media_type=media_type, headers={"Accept-Ranges": "bytes"})

    start, end = parsed_range
    chunk_len = end - start + 1

    def _iter_range() -> Iterator[bytes]:
        remaining = chunk_len
        with path.open("rb") as fh:
            fh.seek(start)
            while remaining > 0:
                buf = fh.read(min(65536, remaining))
                if not buf:
                    break
                remaining -= len(buf)
                yield buf

    return StreamingResponse(
        _iter_range(),
        status_code=206,
        media_type=media_type,
        headers={
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Accept-Ranges": "bytes",
            "Content-Length": str(chunk_len),
        },
    )


@router.get("/items/{item_id}/thumb")
def get_item_thumb(
    item_id: str,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
):
    row = db.get_item_row(item_id)
    if not row or not row["blob_sha256"]:
        raise HTTPException(status_code=404, detail="Thumbnail not found")
    thumb_path = settings.thumbs_dir / f"{row['blob_sha256']}.webp"
    if not thumb_path.exists():
        raise HTTPException(status_code=404, detail="Thumbnail not generated")
    return FileResponse(thumb_path, media_type="image/webp")
