"""End-to-end FastAPI TestClient tests covering REST, uploads, Range streaming, and QA."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from know_tyi.config import Settings
from know_tyi.web.app import create_app


def test_full_api_lifecycle_upload_range_search_qa(tmp_path: Path):
    cfg = Settings(data_dir=tmp_path / "data", local_workers=1)
    app = create_app(cfg, start_local_pool=False)

    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/v1/health").json()["status"] == "ok"

        # Create collection
        col_resp = client.post("/api/v1/collections", json={"name": "架构文档", "description": "测试集合"})
        assert col_resp.status_code == 200
        col_id = col_resp.json()["collection"]["id"]

        # Create note and verify immediate Chinese hybrid search
        note_resp = client.post(
            "/api/v1/items/note",
            json={
                "title": "Antigravity 集成",
                "content": "使用 know-tyi-work 并发子会话消费问答任务，并隔离 know-dev 会话。",
                "collection_id": col_id,
                "tags": ["agent", "hook"],
            },
        )
        assert note_resp.status_code == 200
        note_id = note_resp.json()["item"]["id"]

        search_resp = client.get("/api/v1/search", params={"q": "并发子会话"})
        assert search_resp.status_code == 200
        hits = search_resp.json()["hits"]
        assert hits and hits[0]["item_id"] == note_id

        # Upload binary file and test HTTP Range streaming (206 Partial Content)
        payload = b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        up_resp = client.post(
            "/api/v1/items/upload",
            files={"files": ("sample.txt", payload, "text/plain")},
            data={"collection_id": col_id, "tags": "upload"},
        )
        assert up_resp.status_code == 200
        up_item_id = up_resp.json()["items"][0]["id"]

        range_resp = client.get(f"/api/v1/items/{up_item_id}/raw", headers={"Range": "bytes=0-9"})
        assert range_resp.status_code == 206
        assert range_resp.content == b"0123456789"
        assert range_resp.headers["content-range"].startswith("bytes 0-9/")

        # Enqueue QA and complete via task API
        qa_resp = client.post("/api/v1/qa", json={"question": "如何隔离开发会话", "engine": "antigravity"})
        assert qa_resp.status_code == 200
        qa_id = qa_resp.json()["qa"]["id"]
        task_id = qa_resp.json()["task"]["id"]

        claim = client.post("/api/v1/tasks/claim", json={"worker_id": "t-w", "execution_targets": ["agent"]})
        assert claim.json()["task"]["id"] == task_id

        comp = client.post(
            f"/api/v1/tasks/{task_id}/complete",
            json={
                "worker_id": "t-w",
                "result": {
                    "answer_markdown": "通过注册表隔离 know-dev [1]。",
                    "citations": [],
                    "engine_used": "antigravity",
                },
            },
        )
        assert comp.status_code == 200
        assert client.get(f"/api/v1/qa/{qa_id}").json()["qa"]["status"] == "completed"

        # Bookmarklet status endpoint
        agy_status = client.get("/api/v1/integrations/antigravity/status")
        assert agy_status.status_code == 200
        assert "javascript:" in agy_status.json()["bookmarklet"]

        # Delete item
        assert client.delete(f"/api/v1/items/{note_id}").status_code == 200
        assert client.get(f"/api/v1/items/{note_id}").status_code == 404
