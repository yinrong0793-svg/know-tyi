"""Non-blocking bulk import orchestrator for giant knowledge bases (directory, URL list, chunked uploads)."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import shutil
from pathlib import Path
from typing import Any

from know_tyi.config import Settings
from know_tyi.db import Database, utc_now_iso
from know_tyi.ingest.media import (
    AUDIO_EXTS,
    DOC_EXTS,
    HTML_EXTS,
    IMAGE_EXTS,
    TEXT_EXTS,
    VIDEO_EXTS,
    classify_media,
    save_blob_bytes,
)
from know_tyi.ingest.urls import validate_http_url
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager

logger = logging.getLogger(__name__)

IGNORED_DIRS = frozenset(
    {
        ".git",
        ".svn",
        ".hg",
        ".venv",
        "venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        "dist",
        "build",
        ".idea",
        ".vscode",
        ".superdev",
    }
)

DEFAULT_SUPPORTED_EXTS = IMAGE_EXTS | AUDIO_EXTS | VIDEO_EXTS | DOC_EXTS | TEXT_EXTS | HTML_EXTS


def _sha256_file_stream(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(chunk_size)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


def _normalize_exts(raw_exts: list[str] | str | None) -> set[str]:
    if not raw_exts:
        return set(DEFAULT_SUPPORTED_EXTS)
    if isinstance(raw_exts, str):
        items = [e.strip().lower() for e in raw_exts.replace("，", ",").split(",") if e.strip()]
    else:
        items = [str(e).strip().lower() for e in raw_exts if str(e).strip()]
    if not items:
        return set(DEFAULT_SUPPORTED_EXTS)
    return {e if e.startswith(".") else f".{e}" for e in items}


def _collect_files(root: Path, allowed_exts: set[str], recursive: bool, max_bytes: int) -> list[tuple[Path, int]]:
    found: list[tuple[Path, int]] = []
    if recursive:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in IGNORED_DIRS and not d.startswith(".git")]
            for fname in filenames:
                p = Path(dirpath) / fname
                if p.suffix.lower() not in allowed_exts:
                    continue
                try:
                    sz = p.stat().st_size
                except OSError:
                    continue
                if 0 < sz <= max_bytes:
                    found.append((p, sz))
    else:
        for p in root.iterdir():
            if not p.is_file() or p.suffix.lower() not in allowed_exts:
                continue
            try:
                sz = p.stat().st_size
            except OSError:
                continue
            if 0 < sz <= max_bytes:
                found.append((p, sz))
    found.sort(key=lambda item: str(item[0]).lower())
    return found


class BulkImportService:
    """Schedules giant-KB imports in non-blocking background slices yielding to interactive traffic."""

    def __init__(self, *, db: Database, task_manager: TaskManager, event_bus: EventBus, settings: Settings):
        self.db = db
        self.tasks = task_manager
        self.events = event_bus
        self.settings = settings
        self._bg_tasks: dict[str, asyncio.Task[None]] = {}

    def _validate_directory(self, directory_path: str) -> Path:
        raw = directory_path.strip()
        if not raw:
            raise ValueError("Directory path is required")
        target = Path(raw).expanduser().resolve()
        if not target.exists() or not target.is_dir():
            raise ValueError(f"Directory does not exist: {target}")
        roots = self.settings.allowed_import_roots
        if roots and not any(target == r or r in target.parents for r in roots):
            raise ValueError("Directory is outside KNOW_TYI_IMPORT_ROOTS allowlist")
        return target

    def start_directory_import(
        self,
        *,
        directory_path: str,
        collection_id: str = "default",
        extensions: list[str] | str | None = None,
        recursive: bool = True,
        skip_duplicates: bool = True,
        link_mode: str = "reference",
        tags: list[str] | None = None,
        max_file_mb: int = 200,
    ) -> dict[str, Any]:
        target = self._validate_directory(directory_path)
        allowed_exts = _normalize_exts(extensions)
        mode = "copy" if link_mode == "copy" else "reference"
        batch = self.db.create_batch(
            kind="directory",
            title=f"目录批量导入：{target.name or str(target)}",
            collection_id=collection_id,
            source_desc=str(target),
            status="scanning",
            config={
                "recursive": recursive,
                "skip_duplicates": skip_duplicates,
                "link_mode": mode,
                "extensions": sorted(allowed_exts),
                "tags": tags or [],
                "max_file_mb": max_file_mb,
            },
        )
        self.events.publish("batch.updated", batch)
        coro = self._scan_directory_bg(
            batch_id=batch["id"],
            root=target,
            collection_id=collection_id,
            allowed_exts=allowed_exts,
            recursive=recursive,
            skip_duplicates=skip_duplicates,
            link_mode=mode,
            tags=tags or [],
            max_bytes=max(1, max_file_mb) * 1024 * 1024,
        )
        bg = asyncio.create_task(coro, name=f"know-tyi-scan-{batch['id']}")
        self._bg_tasks[batch["id"]] = bg
        bg.add_done_callback(lambda _t, bid=batch["id"]: self._bg_tasks.pop(bid, None))
        return batch

    async def _scan_directory_bg(
        self,
        *,
        batch_id: str,
        root: Path,
        collection_id: str,
        allowed_exts: set[str],
        recursive: bool,
        skip_duplicates: bool,
        link_mode: str,
        tags: list[str],
        max_bytes: int,
    ) -> None:
        try:
            files = await asyncio.to_thread(_collect_files, root, allowed_exts, recursive, max_bytes)
            total = len(files)
            batch = self.db.update_batch(batch_id, total_count=total)
            if batch:
                self.events.publish("batch.updated", batch)
            if total == 0:
                done_batch = self.db.update_batch(batch_id, status="completed", completed_at=utc_now_iso())
                if done_batch:
                    self.events.publish("batch.updated", done_batch)
                return

            skipped = 0
            enqueued = 0
            chunk_size = 25

            for start in range(0, total, chunk_size):
                cur = self.db.get_batch(batch_id)
                if cur is None or cur["status"] == "cancelled":
                    return
                while cur and cur["status"] == "paused":
                    await asyncio.sleep(0.4)
                    cur = self.db.get_batch(batch_id)
                    if cur is None or cur["status"] == "cancelled":
                        return

                slice_files = files[start : start + chunk_size]
                for fpath, fsize in slice_files:
                    rel_uri = str(fpath.relative_to(root)).replace("\\", "/")
                    source_uri = f"{root.name}/{rel_uri}" if root.name else rel_uri

                    # Compute fast SHA-256 only when deduplicating or copying.
                    sha256 = ""
                    if skip_duplicates or link_mode == "copy":
                        try:
                            sha256 = await asyncio.to_thread(_sha256_file_stream, fpath)
                        except OSError:
                            skipped += 1
                            continue

                    if skip_duplicates and self.db.find_existing_item_dedup(
                        collection_id=collection_id,
                        source_uri=source_uri,
                        byte_size=fsize,
                        blob_sha256=sha256,
                    ):
                        skipped += 1
                        continue

                    blob_path = str(fpath)
                    if link_mode == "copy":
                        ext = fpath.suffix.lower()[:16] or ".bin"
                        dest = self.settings.blobs_dir / f"{sha256}{ext}"
                        if not dest.exists():
                            await asyncio.to_thread(shutil.copy2, fpath, dest)
                        blob_path = str(dest)

                    source_type, media_kind, mime_type = classify_media(fpath.name)
                    title = fpath.stem.replace("_", " ").replace("-", " ").strip() or fpath.name
                    item = self.db.create_item(
                        title=title,
                        source_type=source_type,
                        media_kind=media_kind,
                        collection_id=collection_id,
                        mime_type=mime_type,
                        source_uri=source_uri,
                        blob_path=blob_path,
                        blob_sha256=sha256,
                        byte_size=fsize,
                        capture_mode="bulk_reference" if link_mode == "reference" else "bulk_copy",
                        status="pending",
                        tags=tags,
                        metadata={"filename": fpath.name, "batch_id": batch_id, "link_mode": link_mode},
                    )
                    self.tasks.enqueue(
                        task_type="ingest_file",
                        execution_target="local",
                        priority=8,
                        batch_id=batch_id,
                        item_id=item["id"],
                        payload={
                            "file_path": blob_path,
                            "filename": fpath.name,
                            "mime_type": mime_type,
                            "sha256": sha256,
                        },
                    )
                    enqueued += 1

                prog = self.db.update_batch(batch_id, skipped_count=skipped)
                if prog:
                    self.events.publish("batch.updated", prog)
                # Yield event loop so search, Q&A, and SSE never stall during giant imports.
                await asyncio.sleep(0.01)

            if enqueued == 0:
                final_batch = self.db.update_batch(
                    batch_id,
                    status="completed",
                    skipped_count=skipped,
                    completed_at=utc_now_iso(),
                )
            else:
                final_batch = self.db.update_batch(batch_id, status="running", skipped_count=skipped)
                final_batch = self.db.recompute_batch_progress(batch_id) or final_batch
            if final_batch:
                self.events.publish("batch.updated", final_batch)
        except Exception as exc:
            logger.exception("Bulk directory scan failed for batch %s: %s", batch_id, exc)
            failed = self.db.update_batch(batch_id, status="failed", error_message=str(exc), completed_at=utc_now_iso())
            if failed:
                self.events.publish("batch.updated", failed)

    def start_url_batch(
        self,
        *,
        urls: list[str],
        collection_id: str = "default",
        capture_mode: str = "auto",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        valid_urls: list[str] = []
        seen: set[str] = set()
        for raw in urls:
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            try:
                clean = validate_http_url(line)
            except ValueError:
                continue
            if clean not in seen:
                seen.add(clean)
                valid_urls.append(clean)

        if not valid_urls:
            raise ValueError("No valid http:// or https:// URLs provided")

        batch = self.db.create_batch(
            kind="urls",
            title=f"链接批量采集 ({len(valid_urls)} 条)",
            collection_id=collection_id,
            source_desc=f"{len(valid_urls)} URLs",
            status="running",
            total_count=len(valid_urls),
            config={"capture_mode": capture_mode, "tags": tags or []},
        )
        is_agent = capture_mode == "agent_browser"
        for url in valid_urls:
            item = self.db.create_item(
                title=url,
                source_type="auth_url" if is_agent else "url",
                media_kind="webpage",
                collection_id=collection_id,
                mime_type="text/html",
                source_uri=url,
                capture_mode=capture_mode,
                status="pending",
                tags=tags or [],
                metadata={"batch_id": batch["id"]},
            )
            self.tasks.enqueue(
                task_type="ingest_url",
                execution_target="agent" if is_agent else "local",
                priority=8,
                batch_id=batch["id"],
                item_id=item["id"],
                payload={"url": url, "capture_mode": capture_mode},
            )
        refreshed = self.db.recompute_batch_progress(batch["id"]) or batch
        self.events.publish("batch.updated", refreshed)
        return refreshed

    def init_upload_batch(
        self,
        *,
        title: str,
        collection_id: str = "default",
        expected_files: int = 0,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        batch = self.db.create_batch(
            kind="upload",
            title=title.strip() or "文件夹批量上传",
            collection_id=collection_id,
            source_desc=f"{expected_files} files",
            status="scanning",
            total_count=max(0, expected_files),
            config={"tags": tags or []},
        )
        self.events.publish("batch.updated", batch)
        return batch

    def enqueue_uploaded_blob(
        self,
        *,
        batch_id: str,
        filename: str,
        content_type: str | None,
        data: bytes,
        skip_duplicates: bool = True,
    ) -> dict[str, Any]:
        batch = self.db.get_batch(batch_id)
        if batch is None:
            raise ValueError("Batch not found")
        collection_id = batch["collection_id"]
        tags = list(batch["config"].get("tags") or [])
        blob_path, sha256, byte_size = save_blob_bytes(self.settings.blobs_dir, filename, data)
        if skip_duplicates and self.db.find_existing_item_dedup(
            collection_id=collection_id,
            source_uri=filename,
            byte_size=byte_size,
            blob_sha256=sha256,
        ):
            self.db.update_batch(batch_id, skipped_count=batch["skipped_count"] + 1)
            return {"skipped": True, "filename": filename}

        source_type, media_kind, mime_type = classify_media(filename, content_type)
        title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename
        item = self.db.create_item(
            title=title,
            source_type=source_type,
            media_kind=media_kind,
            collection_id=collection_id,
            mime_type=mime_type,
            source_uri=filename,
            blob_path=str(blob_path),
            blob_sha256=sha256,
            byte_size=byte_size,
            capture_mode="bulk_upload",
            status="pending",
            tags=tags,
            metadata={"filename": filename, "batch_id": batch_id},
        )
        task = self.tasks.enqueue(
            task_type="ingest_file",
            execution_target="local",
            priority=8,
            batch_id=batch_id,
            item_id=item["id"],
            payload={"file_path": str(blob_path), "filename": filename, "mime_type": mime_type, "sha256": sha256},
        )
        return {"skipped": False, "item": item, "task": task}

    def finalize_upload_batch(self, batch_id: str, total_count: int | None = None) -> dict[str, Any] | None:
        batch = self.db.get_batch(batch_id)
        if batch is None:
            return None
        updates: dict[str, Any] = {"status": "running"}
        if total_count is not None and total_count > 0:
            updates["total_count"] = total_count
        self.db.update_batch(batch_id, **updates)
        refreshed = self.db.recompute_batch_progress(batch_id)
        if refreshed:
            self.events.publish("batch.updated", refreshed)
        return refreshed

    def pause_batch(self, batch_id: str) -> dict[str, Any] | None:
        batch = self.db.get_batch(batch_id)
        if batch is None or batch["status"] in {"completed", "completed_with_errors", "cancelled", "failed"}:
            return batch
        updated = self.db.update_batch(batch_id, status="paused")
        if updated:
            self.events.publish("batch.updated", updated)
        return updated

    def resume_batch(self, batch_id: str) -> dict[str, Any] | None:
        batch = self.db.get_batch(batch_id)
        if batch is None or batch["status"] != "paused":
            return batch
        new_status = "scanning" if batch_id in self._bg_tasks else "running"
        updated = self.db.update_batch(batch_id, status=new_status)
        updated = self.db.recompute_batch_progress(batch_id) or updated
        if updated:
            self.events.publish("batch.updated", updated)
        return updated

    def cancel_batch(self, batch_id: str) -> dict[str, Any] | None:
        batch = self.db.get_batch(batch_id)
        if batch is None:
            return None
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                "UPDATE tasks SET status = 'cancelled', lease_expires_at = NULL, completed_at = ? WHERE batch_id = ? AND status = 'queued'",
                (now, batch_id),
            )
        updated = self.db.update_batch(batch_id, status="cancelled", completed_at=now)
        if updated:
            self.events.publish("batch.updated", updated)
        return updated
