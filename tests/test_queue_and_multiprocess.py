"""Tests for atomic task leasing, multi-process LocalWorkerPool, lease recovery, and human-in-loop."""

from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from know_tyi.config import Settings
from know_tyi.db import Database
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.workers.local_pool import LocalWorkerPool


def test_atomic_claim_no_double_claim(tmp_path: Path):
    db = Database(tmp_path / "queue.db")
    tm = TaskManager(db, EventBus())
    for i in range(6):
        tm.enqueue(task_type="custom", execution_target="agent", payload={"idx": i})

    def _claim(worker_num: int):
        t = tm.claim(
            worker_id=f"w-{worker_num}",
            worker_kind="antigravity_session",
            execution_targets=["agent"],
        )
        return t["id"] if t else None

    with ThreadPoolExecutor(max_workers=10) as ex:
        results = list(ex.map(_claim, range(10)))

    claimed = [r for r in results if r is not None]
    assert len(claimed) == 6
    assert len(set(claimed)) == 6


def test_needs_human_resume_and_snapshot_override(tmp_path: Path):
    db = Database(tmp_path / "human.db")
    tm = TaskManager(db, EventBus())
    item = db.create_item(
        title="内部文档",
        source_type="auth_url",
        media_kind="webpage",
        source_uri="https://intranet.example/spec",
        status="pending",
    )
    task = tm.enqueue(task_type="ingest_url", execution_target="local", item_id=item["id"], payload={"url": item["source_uri"]})
    tm.mark_needs_human(task["id"], "请先登录", metadata={"http_status": 403})
    assert db.get_item(item["id"])["status"] == "needs_human"

    # Resolve directly via human snapshot paste.
    resumed = tm.resume_from_human(task["id"], override_content="内部接口设计规范核心内容", override_title="内部规范快照")
    assert resumed["status"] == "completed"
    refreshed_item = db.get_item(item["id"], include_chunks=True)
    assert refreshed_item["status"] == "ready"
    assert len(refreshed_item["chunks"]) >= 1
    assert "内部接口设计规范" in refreshed_item["raw_text"]


async def test_local_multiprocess_pool_executes_real_child_pids(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", local_workers=2)
    cfg.ensure_dirs()
    db = Database(cfg.resolved_db_path)
    bus = EventBus()
    tm = TaskManager(db, bus)
    pool = LocalWorkerPool(db=db, task_manager=tm, event_bus=bus, settings=cfg, max_workers=2)

    file_ids = []
    for idx in range(3):
        p = tmp_path / f"doc_{idx}.md"
        p.write_text(f"# 文档 {idx}\n这是第 {idx} 份多进程解析测试内容。", encoding="utf-8")
        it = db.create_item(
            title=f"doc_{idx}",
            source_type="file",
            media_kind="text",
            blob_path=str(p),
            status="pending",
        )
        tm.enqueue(
            task_type="ingest_file",
            execution_target="local",
            item_id=it["id"],
            payload={"file_path": str(p), "filename": p.name, "mime_type": "text/markdown", "sha256": f"sha{idx}"},
        )
        file_ids.append(it["id"])

    await pool.start()
    try:
        for _ in range(40):
            statuses = [db.get_item(i)["status"] for i in file_ids]
            if all(s == "ready" for s in statuses):
                break
            await asyncio.sleep(0.25)
    finally:
        await pool.stop()

    for i in file_ids:
        item = db.get_item(i, include_chunks=True)
        assert item["status"] == "ready"
        assert len(item["chunks"]) >= 1
    tasks = db.list_tasks(task_type="ingest_file")
    pids = {t["result"].get("worker_pid") for t in tasks}
    assert pids and all(isinstance(p, int) and p > 0 for p in pids)
