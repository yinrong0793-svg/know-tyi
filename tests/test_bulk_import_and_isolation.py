"""Tests for non-blocking bulk import, dual-lane bulkhead isolation, and full-permission Agent API."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from know_tyi.config import Settings
from know_tyi.db import Database
from know_tyi.ingest.bulk import BulkImportService
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.web.app import create_app
from know_tyi.workers.local_pool import LocalWorkerPool


def _build_nested_corpus(root: Path, count: int = 18) -> None:
    (root / "notes").mkdir(parents=True, exist_ok=True)
    (root / "media").mkdir(parents=True, exist_ok=True)
    (root / ".git").mkdir(parents=True, exist_ok=True)
    (root / "node_modules").mkdir(parents=True, exist_ok=True)

    # Ignored files must never enter KB
    (root / ".git" / "config").write_text("[core]\n", encoding="utf-8")
    (root / "node_modules" / "ignored.js").write_text("console.log(1);", encoding="utf-8")

    for i in range(count - 2):
        ext = ".md" if i % 2 == 0 else ".txt"
        (root / "notes" / f"doc_{i:02d}{ext}").write_text(
            f"# Bulk Doc {i}\n\n这是一个用于批量导入压测的文档，编号 {i}，关键词：并发批处理隔离。",
            encoding="utf-8",
        )
    (root / "notes" / "page.html").write_text(
        "<html><head><title>Bulk HTML</title></head><body><main>Bulk HTML content ok.</main></body></html>",
        encoding="utf-8",
    )
    Image.new("RGB", (64, 64), color=(59, 130, 246)).save(root / "media" / "pic.png")


async def test_bulk_directory_import_dedup_and_bulkhead_isolation(tmp_path: Path):
    corpus = tmp_path / "giant_corpus"
    _build_nested_corpus(corpus, count=18)

    cfg = Settings(data_dir=tmp_path / "data", local_workers=2, bulk_workers=2)
    cfg.ensure_dirs()
    db = Database(cfg.resolved_db_path)
    bus = EventBus()
    tm = TaskManager(db, bus)
    bulk = BulkImportService(db=db, task_manager=tm, event_bus=bus, settings=cfg)
    pool = LocalWorkerPool(db=db, task_manager=tm, event_bus=bus, settings=cfg)

    await pool.start()
    try:
        batch = bulk.start_directory_import(
            directory_path=str(corpus),
            collection_id="default",
            recursive=True,
            skip_duplicates=True,
            link_mode="reference",
            tags=["bulk-test"],
        )
        assert batch["status"] in {"scanning", "running"}

        # Immediately submit an interactive QA task while bulk import runs.
        qa = db.create_qa_session(question="并发批处理隔离", engine="local")
        qa_task = tm.enqueue(
            task_type="qa",
            execution_target="local",
            priority=1,
            qa_id=qa["id"],
            payload={"question": "并发批处理隔离", "engine": "local", "top_k": 3},
        )

        # Wait for QA & bulk batch completion.
        for _ in range(80):
            cur_qa = db.get_qa_session(qa["id"])
            cur_b = db.get_batch(batch["id"])
            if cur_qa["status"] == "completed" and cur_b["status"] == "completed":
                break
            await asyncio.sleep(0.25)

        cur_qa = db.get_qa_session(qa["id"])
        cur_qa_task = db.get_task(qa_task["id"])
        assert cur_qa["status"] == "completed"
        assert cur_qa_task["assigned_worker"].startswith("local-interactive-")

        cur_b = db.get_batch(batch["id"])
        assert cur_b["status"] == "completed"
        assert cur_b["total_count"] == 18
        assert cur_b["completed_count"] == 18
        assert cur_b["skipped_count"] == 0

        bulk_tasks = [t for t in db.list_tasks(task_type="ingest_file", limit=50) if t["batch_id"] == batch["id"]]
        assert len(bulk_tasks) == 18
        assert all(t["assigned_worker"].startswith("local-bulk-") for t in bulk_tasks)
        assert pool.telemetry()["bulk_child_pids"]

        # Re-importing the same directory skips all 18 duplicates.
        batch2 = bulk.start_directory_import(
            directory_path=str(corpus),
            collection_id="default",
            recursive=True,
            skip_duplicates=True,
            link_mode="reference",
        )
        for _ in range(40):
            cur_b2 = db.get_batch(batch2["id"])
            if cur_b2["status"] == "completed":
                break
            await asyncio.sleep(0.15)
        cur_b2 = db.get_batch(batch2["id"])
        assert cur_b2["status"] == "completed"
        assert cur_b2["total_count"] == 18
        assert cur_b2["skipped_count"] == 18
        assert cur_b2["completed_count"] == 0
    finally:
        await pool.stop()


def test_full_permission_agent_api_llms_txt_collections_and_batch_controls(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", api_token="test-secret-token")
    app = create_app(cfg, start_local_pool=False)

    with TestClient(app) as client:
        # Discovery endpoints remain readable
        llms = client.get("/llms.txt")
        assert llms.status_code == 200
        assert "Full-Permission Agent Guide" in llms.text

        manifest = client.get("/api/v1/agent/manifest")
        assert manifest.status_code == 200
        assert manifest.json()["mcp"]["tool_count"] == 22

        # Mutating calls enforce token via Bearer OR X-API-Key
        assert client.post("/api/v1/collections", json={"name": "NoAuth"}).status_code == 401
        auth_headers = {"X-API-Key": "test-secret-token"}

        c_resp = client.post("/api/v1/collections", json={"name": "Agents", "description": "v1"}, headers=auth_headers)
        assert c_resp.status_code == 200
        cid = c_resp.json()["collection"]["id"]

        p_resp = client.patch(f"/api/v1/collections/{cid}", json={"name": "Agents Renamed"}, headers=auth_headers)
        assert p_resp.status_code == 200
        assert p_resp.json()["collection"]["name"] == "Agents Renamed"

        # Create 2 notes, bulk move, export, bulk delete
        n1 = client.post("/api/v1/items/note", json={"title": "N1", "content": "alpha"}, headers=auth_headers).json()["item"]["id"]
        n2 = client.post("/api/v1/items/note", json={"title": "N2", "content": "beta"}, headers=auth_headers).json()["item"]["id"]
        mv = client.post("/api/v1/items/bulk-move", json={"item_ids": [n1, n2], "collection_id": cid}, headers=auth_headers)
        assert mv.status_code == 200 and mv.json()["moved_count"] == 2

        exp = client.get("/api/v1/export", params={"collection_id": cid}, headers=auth_headers)
        assert exp.status_code == 200 and exp.json()["items_count"] == 2

        # Chunked upload batch init -> upload -> finalize
        init_b = client.post(
            "/api/v1/batches/upload/init",
            json={"title": "Chunked Upload", "collection_id": cid, "expected_files": 2},
            headers=auth_headers,
        )
        assert init_b.status_code == 200

        # HTTP directory batch endpoint must return 200 without RuntimeError (async route)
        dir_root = tmp_path / "http_dir"
        dir_root.mkdir()
        (dir_root / "hello.md").write_text("# Hello HTTP Batch\nBody text.", encoding="utf-8")
        http_dir_resp = client.post(
            "/api/v1/batches/directory",
            json={"directory_path": str(dir_root), "collection_id": cid, "link_mode": "reference"},
            headers=auth_headers,
        )
        assert http_dir_resp.status_code == 200
        assert http_dir_resp.json()["batch"]["status"] in {"scanning", "running", "completed"}
        bid = init_b.json()["batch"]["id"]
        up_b = client.post(
            f"/api/v1/batches/{bid}/upload",
            files=[("files", ("a.txt", b"hello alpha", "text/plain")), ("files", ("b.txt", b"hello beta", "text/plain"))],
            headers=auth_headers,
        )
        assert up_b.status_code == 200 and up_b.json()["uploaded"] == 2
        fin_b = client.post(f"/api/v1/batches/{bid}/finalize", json={"total_count": 2}, headers=auth_headers)
        assert fin_b.status_code == 200 and fin_b.json()["batch"]["status"] == "running"

        # Pause -> Resume -> Cancel
        assert client.post(f"/api/v1/batches/{bid}/pause", headers=auth_headers).json()["batch"]["status"] == "paused"
        assert client.post(f"/api/v1/batches/{bid}/resume", headers=auth_headers).json()["batch"]["status"] == "running"
        assert client.post(f"/api/v1/batches/{bid}/cancel", headers=auth_headers).json()["batch"]["status"] == "cancelled"

        # Bulk delete & delete collection
        dl = client.post("/api/v1/items/bulk-delete", json={"item_ids": [n1, n2]}, headers=auth_headers)
        assert dl.status_code == 200 and dl.json()["deleted_count"] == 2
        assert client.delete(f"/api/v1/collections/{cid}", headers=auth_headers).status_code == 200
