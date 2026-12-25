"""SQLite WAL database layer with atomic task leasing and FTS5 indexing."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS collections (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY,
    collection_id TEXT NOT NULL DEFAULT 'default',
    title TEXT NOT NULL,
    source_type TEXT NOT NULL,
    media_kind TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
    source_uri TEXT NOT NULL DEFAULT '',
    blob_path TEXT NOT NULL DEFAULT '',
    blob_sha256 TEXT NOT NULL DEFAULT '',
    byte_size INTEGER NOT NULL DEFAULT 0,
    capture_mode TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'pending',
    summary TEXT NOT NULL DEFAULT '',
    tags_json TEXT NOT NULL DEFAULT '[]',
    metadata_json TEXT NOT NULL DEFAULT '{}',
    raw_text TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (collection_id) REFERENCES collections(id) ON DELETE RESTRICT
);

CREATE INDEX IF NOT EXISTS idx_items_collection ON items(collection_id);
CREATE INDEX IF NOT EXISTS idx_items_status ON items(status);
CREATE INDEX IF NOT EXISTS idx_items_source_type ON items(source_type);
CREATE INDEX IF NOT EXISTS idx_items_media_kind ON items(media_kind);
CREATE INDEX IF NOT EXISTS idx_items_created ON items(created_at DESC);

CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    item_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    locator TEXT NOT NULL DEFAULT '',
    char_start INTEGER NOT NULL DEFAULT 0,
    char_end INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    fts_tokens TEXT NOT NULL,
    vector_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (item_id) REFERENCES items(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_chunks_item ON chunks(item_id, chunk_index);

CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    item_id UNINDEXED,
    title,
    heading,
    fts_tokens
);

CREATE TABLE IF NOT EXISTS qa_sessions (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    collection_id TEXT,
    engine TEXT NOT NULL DEFAULT 'auto',
    status TEXT NOT NULL DEFAULT 'queued',
    answer_markdown TEXT NOT NULL DEFAULT '',
    citations_json TEXT NOT NULL DEFAULT '[]',
    task_id TEXT,
    worker_info_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_qa_created ON qa_sessions(created_at DESC);

CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    collection_id TEXT NOT NULL DEFAULT 'default',
    status TEXT NOT NULL DEFAULT 'scanning',
    source_desc TEXT NOT NULL DEFAULT '',
    config_json TEXT NOT NULL DEFAULT '{}',
    total_count INTEGER NOT NULL DEFAULT 0,
    completed_count INTEGER NOT NULL DEFAULT 0,
    skipped_count INTEGER NOT NULL DEFAULT 0,
    failed_count INTEGER NOT NULL DEFAULT 0,
    needs_human_count INTEGER NOT NULL DEFAULT 0,
    error_message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_batches_status ON batches(status, created_at DESC);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    task_type TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'queued',
    priority INTEGER NOT NULL DEFAULT 5,
    execution_target TEXT NOT NULL DEFAULT 'any',
    batch_id TEXT,
    item_id TEXT,
    qa_id TEXT,
    payload_json TEXT NOT NULL DEFAULT '{}',
    result_json TEXT NOT NULL DEFAULT '{}',
    human_prompt TEXT NOT NULL DEFAULT '',
    error_message TEXT NOT NULL DEFAULT '',
    assigned_worker TEXT NOT NULL DEFAULT '',
    worker_kind TEXT NOT NULL DEFAULT '',
    session_id TEXT NOT NULL DEFAULT '',
    session_title TEXT NOT NULL DEFAULT '',
    attempts INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    lease_expires_at TEXT,
    heartbeat_at TEXT,
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_tasks_status_target ON tasks(status, execution_target, priority, created_at);
CREATE INDEX IF NOT EXISTS idx_tasks_item ON tasks(item_id);
CREATE INDEX IF NOT EXISTS idx_tasks_qa ON tasks(qa_id);

CREATE TABLE IF NOT EXISTS task_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    payload_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_task_events_task ON task_events(task_id, id);

CREATE TABLE IF NOT EXISTS workers (
    worker_id TEXT PRIMARY KEY,
    worker_name TEXT NOT NULL,
    worker_kind TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'worker',
    pid INTEGER,
    capabilities_json TEXT NOT NULL DEFAULT '[]',
    status TEXT NOT NULL DEFAULT 'online',
    current_task_id TEXT,
    max_concurrency INTEGER NOT NULL DEFAULT 1,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    last_heartbeat TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def future_iso(seconds: int) -> str:
    return (datetime.now(UTC) + timedelta(seconds=seconds)).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    raw = uuid.uuid4().hex[:16]
    return f"{prefix}_{raw}" if prefix else raw


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


class Database:
    """Thread-safe SQLite WAL database wrapper for KnowTyi."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._local = threading.local()
        self.init_schema()

    def _get_conn(self) -> sqlite3.Connection:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=15.0,
                check_same_thread=False,
                isolation_level=None,
            )
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            conn.execute("PRAGMA busy_timeout=10000;")
            self._local.conn = conn
        return conn

    def close_thread_conn(self) -> None:
        conn: sqlite3.Connection | None = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    @contextmanager
    def transaction(self, immediate: bool = False):
        conn = self._get_conn()
        with self._lock:
            conn.execute("BEGIN IMMEDIATE" if immediate else "BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def query_all(self, sql: str, params: tuple[Any, ...] = ()) -> list[sqlite3.Row]:
        conn = self._get_conn()
        with self._lock:
            return conn.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple[Any, ...] = ()) -> sqlite3.Row | None:
        conn = self._get_conn()
        with self._lock:
            return conn.execute(sql, params).fetchone()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        conn = self._get_conn()
        with self._lock:
            conn.execute(sql, params)

    def init_schema(self) -> None:
        conn = self._get_conn()
        with self._lock:
            conn.executescript(SCHEMA_SQL)
            # Idempotent migration for pre-batch databases.
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
            if "batch_id" not in cols:
                conn.execute("ALTER TABLE tasks ADD COLUMN batch_id TEXT")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_tasks_batch ON tasks(batch_id)")
            now = utc_now_iso()
            conn.execute(
                """
                INSERT OR IGNORE INTO collections (id, name, description, created_at)
                VALUES ('default', '默认知识库', '默认归档空间，可新建集合分类管理。', ?)
                """,
                (now,),
            )

    # --- Collections ---

    def list_collections(self) -> list[dict[str, Any]]:
        rows = self.query_all(
            """
            SELECT c.id, c.name, c.description, c.created_at,
                   COUNT(i.id) AS item_count
            FROM collections c
            LEFT JOIN items i ON i.collection_id = c.id
            GROUP BY c.id
            ORDER BY CASE WHEN c.id = 'default' THEN 0 ELSE 1 END, c.created_at ASC
            """
        )
        return [dict(r) for r in rows]

    def create_collection(self, name: str, description: str = "") -> dict[str, Any]:
        cid = new_id("col")
        now = utc_now_iso()
        self.execute(
            "INSERT INTO collections (id, name, description, created_at) VALUES (?, ?, ?, ?)",
            (cid, name.strip(), description.strip(), now),
        )
        return {"id": cid, "name": name.strip(), "description": description.strip(), "item_count": 0, "created_at": now}

    def collection_exists(self, collection_id: str) -> bool:
        return self.query_one("SELECT 1 FROM collections WHERE id = ?", (collection_id,)) is not None

    def update_collection(self, collection_id: str, *, name: str | None = None, description: str | None = None) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM collections WHERE id = ?", (collection_id,))
        if row is None:
            return None
        new_name = name.strip() if name is not None else row["name"]
        new_desc = description.strip() if description is not None else row["description"]
        self.execute(
            "UPDATE collections SET name = ?, description = ? WHERE id = ?",
            (new_name, new_desc, collection_id),
        )
        cnt = self.query_one("SELECT COUNT(*) AS cnt FROM items WHERE collection_id = ?", (collection_id,))["cnt"]
        return {"id": collection_id, "name": new_name, "description": new_desc, "item_count": cnt, "created_at": row["created_at"]}

    def delete_collection(self, collection_id: str) -> bool:
        if collection_id == "default":
            raise ValueError("Cannot delete default collection")
        row = self.query_one("SELECT id FROM collections WHERE id = ?", (collection_id,))
        if row is None:
            return False
        with self.transaction(immediate=True) as conn:
            conn.execute("UPDATE items SET collection_id = 'default' WHERE collection_id = ?", (collection_id,))
            conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))
        return True

    # --- Bulk Item Ops & Dedup ---

    def count_items(
        self,
        *,
        q: str = "",
        collection_id: str | None = None,
        source_type: str | None = None,
        media_kind: str | None = None,
        status: str | None = None,
    ) -> int:
        clauses = ["1=1"]
        params: list[Any] = []
        if collection_id:
            clauses.append("collection_id = ?")
            params.append(collection_id)
        if source_type:
            clauses.append("source_type = ?")
            params.append(source_type)
        if media_kind:
            clauses.append("media_kind = ?")
            params.append(media_kind)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if q.strip():
            like = f"%{q.strip()}%"
            clauses.append("(title LIKE ? OR summary LIKE ? OR tags_json LIKE ? OR source_uri LIKE ?)")
            params.extend([like, like, like, like])
        return int(self.query_one(f"SELECT COUNT(*) AS cnt FROM items WHERE {' AND '.join(clauses)}", tuple(params))["cnt"])

    def find_existing_item_dedup(
        self,
        *,
        collection_id: str,
        source_uri: str = "",
        byte_size: int = 0,
        blob_sha256: str = "",
    ) -> str | None:
        if blob_sha256:
            row = self.query_one(
                "SELECT id FROM items WHERE collection_id = ? AND blob_sha256 = ? AND status IN ('ready', 'pending', 'processing') LIMIT 1",
                (collection_id, blob_sha256),
            )
            if row:
                return str(row["id"])
        if source_uri and byte_size > 0:
            row = self.query_one(
                "SELECT id FROM items WHERE collection_id = ? AND source_uri = ? AND byte_size = ? AND status IN ('ready', 'pending', 'processing') LIMIT 1",
                (collection_id, source_uri, byte_size),
            )
            if row:
                return str(row["id"])
        return None

    def bulk_delete_items(self, item_ids: list[str]) -> int:
        ids = [i for i in dict.fromkeys(item_ids) if i]
        if not ids:
            return 0
        placeholders = ",".join("?" for _ in ids)
        with self.transaction(immediate=True) as conn:
            conn.execute(f"DELETE FROM chunks_fts WHERE item_id IN ({placeholders})", tuple(ids))
            cur = conn.execute(f"DELETE FROM items WHERE id IN ({placeholders})", tuple(ids))
            return int(cur.rowcount or 0)

    def bulk_move_items(self, item_ids: list[str], collection_id: str) -> int:
        ids = [i for i in dict.fromkeys(item_ids) if i]
        if not ids:
            return 0
        if not self.collection_exists(collection_id):
            raise ValueError(f"Collection {collection_id} not found")
        placeholders = ",".join("?" for _ in ids)
        now = utc_now_iso()
        with self.transaction(immediate=True) as conn:
            cur = conn.execute(
                f"UPDATE items SET collection_id = ?, updated_at = ? WHERE id IN ({placeholders})",
                (collection_id, now, *ids),
            )
            return int(cur.rowcount or 0)

    # --- Items & Chunks ---

    def row_to_item(self, row: sqlite3.Row, chunk_count: int | None = None) -> dict[str, Any]:
        d = dict(row)
        has_blob = bool(d.get("blob_path")) and Path(d["blob_path"]).exists()
        thumb_path = d.get("blob_sha256")
        has_thumb = False
        if thumb_path:
            # Resolved by API layer via settings.thumbs_dir if present; flag stored in metadata too
            has_thumb = bool(json_loads(d.get("metadata_json"), {}).get("has_thumb", False))
        item_id = d["id"]
        return {
            "id": item_id,
            "collection_id": d["collection_id"],
            "title": d["title"],
            "source_type": d["source_type"],
            "media_kind": d["media_kind"],
            "mime_type": d["mime_type"],
            "source_uri": d["source_uri"],
            "blob_sha256": d["blob_sha256"],
            "byte_size": d["byte_size"],
            "capture_mode": d["capture_mode"],
            "status": d["status"],
            "summary": d["summary"],
            "tags": json_loads(d.get("tags_json"), []),
            "metadata": json_loads(d.get("metadata_json"), {}),
            "error_message": d["error_message"],
            "chunk_count": chunk_count if chunk_count is not None else d.get("chunk_count", 0),
            "has_thumb": has_thumb,
            "has_blob": has_blob,
            "raw_url": f"/api/v1/items/{item_id}/raw" if has_blob else "",
            "thumb_url": f"/api/v1/items/{item_id}/thumb" if has_thumb else "",
            "created_at": d["created_at"],
            "updated_at": d["updated_at"],
        }

    def create_item(
        self,
        *,
        title: str,
        source_type: str,
        media_kind: str,
        collection_id: str = "default",
        mime_type: str = "text/plain",
        source_uri: str = "",
        blob_path: str = "",
        blob_sha256: str = "",
        byte_size: int = 0,
        capture_mode: str = "auto",
        status: str = "pending",
        summary: str = "",
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        raw_text: str = "",
        item_id: str | None = None,
    ) -> dict[str, Any]:
        if not self.collection_exists(collection_id):
            collection_id = "default"
        iid = item_id or new_id("itm")
        now = utc_now_iso()
        self.execute(
            """
            INSERT INTO items (
                id, collection_id, title, source_type, media_kind, mime_type,
                source_uri, blob_path, blob_sha256, byte_size, capture_mode,
                status, summary, tags_json, metadata_json, raw_text, error_message,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
            """,
            (
                iid,
                collection_id,
                title.strip() or "Untitled",
                source_type,
                media_kind,
                mime_type,
                source_uri,
                blob_path,
                blob_sha256,
                byte_size,
                capture_mode,
                status,
                summary,
                json_dumps(tags or []),
                json_dumps(metadata or {}),
                raw_text,
                now,
                now,
            ),
        )
        return self.get_item(iid)  # type: ignore[return-value]

    def get_item_row(self, item_id: str) -> sqlite3.Row | None:
        return self.query_one("SELECT * FROM items WHERE id = ?", (item_id,))

    def get_item(self, item_id: str, include_chunks: bool = False) -> dict[str, Any] | None:
        row = self.query_one(
            """
            SELECT i.*, (SELECT COUNT(*) FROM chunks c WHERE c.item_id = i.id) AS chunk_count
            FROM items i WHERE i.id = ?
            """,
            (item_id,),
        )
        if row is None:
            return None
        out = self.row_to_item(row)
        if include_chunks:
            out["raw_text"] = row["raw_text"]
            out["chunks"] = self.list_chunks(item_id)
        return out

    def list_items(
        self,
        *,
        q: str = "",
        collection_id: str | None = None,
        source_type: str | None = None,
        media_kind: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if collection_id:
            clauses.append("i.collection_id = ?")
            params.append(collection_id)
        if source_type:
            clauses.append("i.source_type = ?")
            params.append(source_type)
        if media_kind:
            clauses.append("i.media_kind = ?")
            params.append(media_kind)
        if status:
            clauses.append("i.status = ?")
            params.append(status)
        if q.strip():
            like = f"%{q.strip()}%"
            clauses.append("(i.title LIKE ? OR i.summary LIKE ? OR i.tags_json LIKE ? OR i.source_uri LIKE ?)")
            params.extend([like, like, like, like])
        sql = f"""
            SELECT i.*, (SELECT COUNT(*) FROM chunks c WHERE c.item_id = i.id) AS chunk_count
            FROM items i
            WHERE {' AND '.join(clauses)}
            ORDER BY i.updated_at DESC, i.created_at DESC
            LIMIT ? OFFSET ?
        """
        params.extend([limit, offset])
        return [self.row_to_item(r) for r in self.query_all(sql, tuple(params))]

    def update_item(self, item_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "collection_id",
            "title",
            "source_type",
            "media_kind",
            "mime_type",
            "source_uri",
            "blob_path",
            "blob_sha256",
            "byte_size",
            "capture_mode",
            "status",
            "summary",
            "tags_json",
            "metadata_json",
            "raw_text",
            "error_message",
        }
        updates: list[str] = []
        params: list[Any] = []
        if "tags" in fields and fields["tags"] is not None:
            fields["tags_json"] = json_dumps(fields.pop("tags"))
        if "metadata" in fields and fields["metadata"] is not None:
            fields["metadata_json"] = json_dumps(fields.pop("metadata"))
        for key, value in fields.items():
            if key in allowed and value is not None:
                updates.append(f"{key} = ?")
                params.append(value)
        if not updates:
            return self.get_item(item_id)
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(item_id)
        self.execute(f"UPDATE items SET {', '.join(updates)} WHERE id = ?", tuple(params))
        return self.get_item(item_id)

    def delete_item(self, item_id: str) -> dict[str, Any] | None:
        row = self.get_item_row(item_id)
        if row is None:
            return None
        info = dict(row)
        with self.transaction(immediate=True) as conn:
            conn.execute("DELETE FROM chunks_fts WHERE item_id = ?", (item_id,))
            conn.execute("DELETE FROM items WHERE id = ?", (item_id,))
        return info

    def replace_item_chunks(self, item_id: str, item_title: str, chunk_records: list[dict[str, Any]]) -> int:
        now = utc_now_iso()
        with self.transaction(immediate=True) as conn:
            conn.execute("DELETE FROM chunks_fts WHERE item_id = ?", (item_id,))
            conn.execute("DELETE FROM chunks WHERE item_id = ?", (item_id,))
            for idx, rec in enumerate(chunk_records):
                cid = rec.get("id") or new_id("chk")
                conn.execute(
                    """
                    INSERT INTO chunks (
                        id, item_id, chunk_index, heading, locator, char_start, char_end,
                        content, fts_tokens, vector_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        cid,
                        item_id,
                        idx,
                        rec.get("heading", ""),
                        rec.get("locator", ""),
                        int(rec.get("char_start", 0)),
                        int(rec.get("char_end", len(rec.get("content", "")))),
                        rec["content"],
                        rec["fts_tokens"],
                        json_dumps(rec.get("vector", {})),
                        now,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO chunks_fts (chunk_id, item_id, title, heading, fts_tokens)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (cid, item_id, item_title, rec.get("heading", ""), rec["fts_tokens"]),
                )
        return len(chunk_records)

    def list_chunks(self, item_id: str) -> list[dict[str, Any]]:
        rows = self.query_all(
            """
            SELECT id, item_id, chunk_index, heading, locator, char_start, char_end, content, created_at
            FROM chunks WHERE item_id = ? ORDER BY chunk_index ASC
            """,
            (item_id,),
        )
        return [dict(r) for r in rows]

    # --- QA Sessions ---

    def row_to_qa(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        return {
            "id": d["id"],
            "question": d["question"],
            "collection_id": d["collection_id"],
            "engine": d["engine"],
            "status": d["status"],
            "answer_markdown": d["answer_markdown"],
            "citations": json_loads(d.get("citations_json"), []),
            "task_id": d["task_id"],
            "worker_info": json_loads(d.get("worker_info_json"), {}),
            "created_at": d["created_at"],
            "completed_at": d["completed_at"],
        }

    def create_qa_session(
        self,
        *,
        question: str,
        collection_id: str | None = None,
        engine: str = "auto",
        task_id: str | None = None,
    ) -> dict[str, Any]:
        qid = new_id("qa")
        now = utc_now_iso()
        self.execute(
            """
            INSERT INTO qa_sessions (
                id, question, collection_id, engine, status, answer_markdown,
                citations_json, task_id, worker_info_json, created_at
            ) VALUES (?, ?, ?, ?, 'queued', '', '[]', ?, '{}', ?)
            """,
            (qid, question, collection_id, engine, task_id, now),
        )
        return self.get_qa_session(qid)  # type: ignore[return-value]

    def get_qa_session(self, qa_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM qa_sessions WHERE id = ?", (qa_id,))
        return self.row_to_qa(row) if row else None

    def list_qa_sessions(self, limit: int = 40) -> list[dict[str, Any]]:
        rows = self.query_all("SELECT * FROM qa_sessions ORDER BY created_at DESC LIMIT ?", (limit,))
        return [self.row_to_qa(r) for r in rows]

    def update_qa_session(self, qa_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {"status", "answer_markdown", "citations_json", "task_id", "worker_info_json", "completed_at"}
        if "citations" in fields and fields["citations"] is not None:
            fields["citations_json"] = json_dumps(fields.pop("citations"))
        if "worker_info" in fields and fields["worker_info"] is not None:
            fields["worker_info_json"] = json_dumps(fields.pop("worker_info"))
        updates = []
        params: list[Any] = []
        for k, v in fields.items():
            if k in allowed:
                updates.append(f"{k} = ?")
                params.append(v)
        if not updates:
            return self.get_qa_session(qa_id)
        params.append(qa_id)
        self.execute(f"UPDATE qa_sessions SET {', '.join(updates)} WHERE id = ?", tuple(params))
        return self.get_qa_session(qa_id)

    # --- Tasks ---

    def row_to_task(self, row: sqlite3.Row, include_events: bool = False) -> dict[str, Any]:
        d = dict(row)
        out = {
            "id": d["id"],
            "task_type": d["task_type"],
            "status": d["status"],
            "priority": d["priority"],
            "execution_target": d["execution_target"],
            "batch_id": d.get("batch_id"),
            "item_id": d["item_id"],
            "qa_id": d["qa_id"],
            "payload": json_loads(d.get("payload_json"), {}),
            "result": json_loads(d.get("result_json"), {}),
            "human_prompt": d["human_prompt"],
            "error_message": d["error_message"],
            "assigned_worker": d["assigned_worker"],
            "worker_kind": d["worker_kind"],
            "session_id": d["session_id"],
            "session_title": d["session_title"],
            "attempts": d["attempts"],
            "max_attempts": d["max_attempts"],
            "lease_expires_at": d["lease_expires_at"],
            "heartbeat_at": d["heartbeat_at"],
            "created_at": d["created_at"],
            "started_at": d["started_at"],
            "completed_at": d["completed_at"],
            "events": self.list_task_events(d["id"]) if include_events else [],
        }
        return out

    def append_task_event(
        self,
        task_id: str,
        event_type: str,
        message: str = "",
        payload: dict[str, Any] | None = None,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        sql = """
            INSERT INTO task_events (task_id, event_type, message, payload_json, created_at)
            VALUES (?, ?, ?, ?, ?)
        """
        params = (task_id, event_type, message, json_dumps(payload or {}), utc_now_iso())
        if conn is not None:
            conn.execute(sql, params)
        else:
            self.execute(sql, params)

    def list_task_events(self, task_id: str) -> list[dict[str, Any]]:
        rows = self.query_all(
            "SELECT * FROM task_events WHERE task_id = ? ORDER BY id ASC",
            (task_id,),
        )
        return [
            {
                "id": r["id"],
                "task_id": r["task_id"],
                "event_type": r["event_type"],
                "message": r["message"],
                "payload": json_loads(r["payload_json"], {}),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def create_task(
        self,
        *,
        task_type: str,
        execution_target: str = "any",
        priority: int = 5,
        batch_id: str | None = None,
        item_id: str | None = None,
        qa_id: str | None = None,
        payload: dict[str, Any] | None = None,
        max_attempts: int = 3,
    ) -> dict[str, Any]:
        tid = new_id("tsk")
        now = utc_now_iso()
        with self.transaction(immediate=True) as conn:
            conn.execute(
                """
                INSERT INTO tasks (
                    id, task_type, status, priority, execution_target, batch_id, item_id, qa_id,
                    payload_json, result_json, human_prompt, error_message, assigned_worker,
                    worker_kind, session_id, session_title, attempts, max_attempts, created_at
                ) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?, '{}', '', '', '', '', '', '', 0, ?, ?)
                """,
                (tid, task_type, priority, execution_target, batch_id, item_id, qa_id, json_dumps(payload or {}), max_attempts, now),
            )
            self.append_task_event(
                tid,
                "queued",
                f"Task {task_type} queued (target={execution_target})",
                {"execution_target": execution_target},
                conn=conn,
            )
        return self.get_task(tid, include_events=True)  # type: ignore[return-value]

    def get_task(self, task_id: str, include_events: bool = True) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return self.row_to_task(row, include_events=include_events) if row else None

    def list_tasks(
        self,
        *,
        status: str | None = None,
        execution_target: str | None = None,
        task_type: str | None = None,
        limit: int = 80,
    ) -> list[dict[str, Any]]:
        clauses = ["1=1"]
        params: list[Any] = []
        if status:
            statuses = [s.strip() for s in status.split(",") if s.strip()]
            if len(statuses) == 1:
                clauses.append("status = ?")
                params.append(statuses[0])
            elif statuses:
                placeholders = ",".join("?" for _ in statuses)
                clauses.append(f"status IN ({placeholders})")
                params.extend(statuses)
        if execution_target:
            targets = [t.strip() for t in execution_target.split(",") if t.strip()]
            if len(targets) == 1:
                clauses.append("execution_target = ?")
                params.append(targets[0])
            elif targets:
                placeholders = ",".join("?" for _ in targets)
                clauses.append(f"execution_target IN ({placeholders})")
                params.extend(targets)
        if task_type:
            clauses.append("task_type = ?")
            params.append(task_type)
        sql = f"""
            SELECT * FROM tasks
            WHERE {' AND '.join(clauses)}
            ORDER BY
                CASE status
                    WHEN 'needs_human' THEN 0
                    WHEN 'running' THEN 1
                    WHEN 'leased' THEN 2
                    WHEN 'queued' THEN 3
                    WHEN 'failed' THEN 4
                    ELSE 5
                END,
                priority ASC,
                created_at DESC
            LIMIT ?
        """
        params.append(limit)
        return [self.row_to_task(r, include_events=False) for r in self.query_all(sql, tuple(params))]

    def claim_next_task(
        self,
        *,
        worker_id: str,
        worker_kind: str,
        execution_targets: list[str],
        task_types: list[str] | None = None,
        lease_seconds: int = 180,
        session_id: str = "",
        session_title: str = "",
        lane: str = "all",
    ) -> dict[str, Any] | None:
        if not execution_targets:
            return None
        now = utc_now_iso()
        lease_until = future_iso(lease_seconds)
        with self.transaction(immediate=True) as conn:
            t_placeholders = ",".join("?" for _ in execution_targets)
            clauses = ["status = 'queued'", f"execution_target IN ({t_placeholders})"]
            params: list[Any] = list(execution_targets)
            if task_types:
                type_placeholders = ",".join("?" for _ in task_types)
                clauses.append(f"task_type IN ({type_placeholders})")
                params.extend(task_types)
            if lane == "interactive":
                clauses.append("(batch_id IS NULL OR task_type = 'qa')")
            elif lane == "bulk":
                clauses.append(
                    "batch_id IS NOT NULL AND batch_id IN (SELECT id FROM batches WHERE status IN ('scanning', 'running'))"
                )
            row = conn.execute(
                f"""
                SELECT * FROM tasks
                WHERE {' AND '.join(clauses)}
                ORDER BY priority ASC, created_at ASC
                LIMIT 1
                """,
                tuple(params),
            ).fetchone()
            if row is None:
                return None
            tid = row["id"]
            conn.execute(
                """
                UPDATE tasks
                SET status = 'leased',
                    assigned_worker = ?,
                    worker_kind = ?,
                    session_id = ?,
                    session_title = ?,
                    attempts = attempts + 1,
                    lease_expires_at = ?,
                    heartbeat_at = ?,
                    started_at = COALESCE(started_at, ?)
                WHERE id = ? AND status = 'queued'
                """,
                (worker_id, worker_kind, session_id, session_title, lease_until, now, now, tid),
            )
            self.append_task_event(
                tid,
                "leased",
                f"Leased by {worker_id} ({worker_kind})",
                {"worker_id": worker_id, "session_id": session_id, "session_title": session_title},
                conn=conn,
            )
        return self.get_task(tid, include_events=True)

    # --- Workers ---

    def upsert_worker(
        self,
        *,
        worker_id: str,
        worker_name: str,
        worker_kind: str,
        role: str = "worker",
        pid: int | None = None,
        capabilities: list[str] | None = None,
        status: str = "online",
        current_task_id: str | None = None,
        max_concurrency: int = 1,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        existing = self.query_one("SELECT created_at FROM workers WHERE worker_id = ?", (worker_id,))
        created_at = existing["created_at"] if existing else now
        self.execute(
            """
            INSERT INTO workers (
                worker_id, worker_name, worker_kind, role, pid, capabilities_json,
                status, current_task_id, max_concurrency, metadata_json, last_heartbeat, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(worker_id) DO UPDATE SET
                worker_name = excluded.worker_name,
                worker_kind = excluded.worker_kind,
                role = excluded.role,
                pid = excluded.pid,
                capabilities_json = excluded.capabilities_json,
                status = excluded.status,
                current_task_id = excluded.current_task_id,
                max_concurrency = excluded.max_concurrency,
                metadata_json = excluded.metadata_json,
                last_heartbeat = excluded.last_heartbeat
            """,
            (
                worker_id,
                worker_name,
                worker_kind,
                role,
                pid,
                json_dumps(capabilities or []),
                status,
                current_task_id,
                max_concurrency,
                json_dumps(metadata or {}),
                now,
                created_at,
            ),
        )
        return self.get_worker(worker_id)  # type: ignore[return-value]

    def row_to_worker(self, row: sqlite3.Row, alive_seconds: int = 45) -> dict[str, Any]:
        d = dict(row)
        try:
            hb = datetime.fromisoformat(d["last_heartbeat"])
            is_alive = (datetime.now(UTC) - hb).total_seconds() <= alive_seconds
        except Exception:
            is_alive = False
        return {
            "worker_id": d["worker_id"],
            "worker_name": d["worker_name"],
            "worker_kind": d["worker_kind"],
            "role": d["role"],
            "pid": d["pid"],
            "capabilities": json_loads(d.get("capabilities_json"), []),
            "status": d["status"] if is_alive else "offline",
            "current_task_id": d["current_task_id"],
            "max_concurrency": d["max_concurrency"],
            "metadata": json_loads(d.get("metadata_json"), {}),
            "last_heartbeat": d["last_heartbeat"],
            "created_at": d["created_at"],
            "is_alive": is_alive,
        }

    def get_worker(self, worker_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM workers WHERE worker_id = ?", (worker_id,))
        return self.row_to_worker(row) if row else None

    def list_workers(self) -> list[dict[str, Any]]:
        rows = self.query_all("SELECT * FROM workers ORDER BY worker_kind ASC, last_heartbeat DESC")
        return [self.row_to_worker(r) for r in rows]

    def heartbeat_worker(
        self,
        worker_id: str,
        *,
        status: str = "online",
        current_task_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        existing = self.query_one("SELECT metadata_json FROM workers WHERE worker_id = ?", (worker_id,))
        if existing is None:
            return None
        merged_meta = json_loads(existing["metadata_json"], {})
        if metadata:
            merged_meta.update(metadata)
        self.execute(
            """
            UPDATE workers
            SET status = ?, current_task_id = ?, metadata_json = ?, last_heartbeat = ?
            WHERE worker_id = ?
            """,
            (status, current_task_id, json_dumps(merged_meta), utc_now_iso(), worker_id),
        )
        return self.get_worker(worker_id)

    # --- Batches ---

    def row_to_batch(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        total = int(d["total_count"] or 0)
        done = int(d["completed_count"] or 0) + int(d["skipped_count"] or 0) + int(d["failed_count"] or 0) + int(d["needs_human_count"] or 0)
        pct = round((done / total) * 100, 1) if total > 0 else (100.0 if d["status"] == "completed" else 0.0)
        return {
            "id": d["id"],
            "kind": d["kind"],
            "title": d["title"],
            "collection_id": d["collection_id"],
            "status": d["status"],
            "source_desc": d["source_desc"],
            "config": json_loads(d.get("config_json"), {}),
            "total_count": total,
            "completed_count": int(d["completed_count"] or 0),
            "skipped_count": int(d["skipped_count"] or 0),
            "failed_count": int(d["failed_count"] or 0),
            "needs_human_count": int(d["needs_human_count"] or 0),
            "progress_pct": min(100.0, pct),
            "error_message": d["error_message"],
            "created_at": d["created_at"],
            "updated_at": d["updated_at"],
            "completed_at": d["completed_at"],
        }

    def create_batch(
        self,
        *,
        kind: str,
        title: str,
        collection_id: str = "default",
        source_desc: str = "",
        status: str = "scanning",
        config: dict[str, Any] | None = None,
        total_count: int = 0,
    ) -> dict[str, Any]:
        if not self.collection_exists(collection_id):
            collection_id = "default"
        bid = new_id("bat")
        now = utc_now_iso()
        self.execute(
            """
            INSERT INTO batches (
                id, kind, title, collection_id, status, source_desc, config_json,
                total_count, completed_count, skipped_count, failed_count, needs_human_count,
                error_message, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, 0, 0, '', ?, ?)
            """,
            (bid, kind, title.strip() or kind, collection_id, status, source_desc, json_dumps(config or {}), total_count, now, now),
        )
        return self.get_batch(bid)  # type: ignore[return-value]

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT * FROM batches WHERE id = ?", (batch_id,))
        return self.row_to_batch(row) if row else None

    def list_batches(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = self.query_all("SELECT * FROM batches ORDER BY created_at DESC LIMIT ?", (limit,))
        return [self.row_to_batch(r) for r in rows]

    def update_batch(self, batch_id: str, **fields: Any) -> dict[str, Any] | None:
        allowed = {
            "title",
            "status",
            "source_desc",
            "total_count",
            "completed_count",
            "skipped_count",
            "failed_count",
            "needs_human_count",
            "error_message",
            "completed_at",
        }
        updates: list[str] = []
        params: list[Any] = []
        for k, v in fields.items():
            if k in allowed:
                updates.append(f"{k} = ?")
                params.append(v)
        if not updates:
            return self.get_batch(batch_id)
        updates.append("updated_at = ?")
        params.append(utc_now_iso())
        params.append(batch_id)
        self.execute(f"UPDATE batches SET {', '.join(updates)} WHERE id = ?", tuple(params))
        return self.get_batch(batch_id)

    def recompute_batch_progress(self, batch_id: str) -> dict[str, Any] | None:
        row = self.query_one("SELECT status, skipped_count, total_count FROM batches WHERE id = ?", (batch_id,))
        if row is None:
            return None
        counts = {
            r["status"]: int(r["cnt"])
            for r in self.query_all("SELECT status, COUNT(*) AS cnt FROM tasks WHERE batch_id = ? GROUP BY status", (batch_id,))
        }
        completed = counts.get("completed", 0)
        failed = counts.get("failed", 0)
        needs_human = counts.get("needs_human", 0)
        active = counts.get("queued", 0) + counts.get("leased", 0) + counts.get("running", 0)
        cur_status = str(row["status"])
        new_status = cur_status
        completed_at = None
        if cur_status == "running" and active == 0:
            new_status = "completed_with_errors" if (failed > 0 or needs_human > 0) else "completed"
            completed_at = utc_now_iso()
        updates: dict[str, Any] = {
            "completed_count": completed,
            "failed_count": failed,
            "needs_human_count": needs_human,
            "status": new_status,
        }
        if completed_at:
            updates["completed_at"] = completed_at
        return self.update_batch(batch_id, **updates)

    def get_stats(self) -> dict[str, Any]:
        item_counts = {
            r["status"]: r["cnt"]
            for r in self.query_all("SELECT status, COUNT(*) AS cnt FROM items GROUP BY status")
        }
        task_counts = {
            r["status"]: r["cnt"]
            for r in self.query_all("SELECT status, COUNT(*) AS cnt FROM tasks GROUP BY status")
        }
        total_chunks = self.query_one("SELECT COUNT(*) AS cnt FROM chunks")["cnt"]
        total_qa = self.query_one("SELECT COUNT(*) AS cnt FROM qa_sessions")["cnt"]
        batches_active = self.query_one("SELECT COUNT(*) AS cnt FROM batches WHERE status IN ('scanning', 'running')")["cnt"]
        workers = self.list_workers()
        interactive_q = self.query_one(
            "SELECT COUNT(*) AS cnt FROM tasks WHERE status = 'queued' AND (batch_id IS NULL OR task_type = 'qa')"
        )["cnt"]
        bulk_q = self.query_one(
            "SELECT COUNT(*) AS cnt FROM tasks WHERE status = 'queued' AND batch_id IS NOT NULL AND task_type != 'qa'"
        )["cnt"]
        return {
            "items_total": sum(item_counts.values()),
            "items_by_status": item_counts,
            "chunks_total": total_chunks,
            "qa_total": total_qa,
            "tasks_by_status": task_counts,
            "needs_human_count": task_counts.get("needs_human", 0),
            "batches_active": batches_active,
            "interactive_queued": interactive_q,
            "bulk_queued": bulk_q,
            "workers_online": sum(1 for w in workers if w["is_alive"]),
            "workers_total": len(workers),
        }
