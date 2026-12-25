"""Atomic task lifecycle manager connecting ingestion, Q&A, local workers, and Antigravity agents."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from know_tyi.db import Database, future_iso, json_dumps, json_loads, utc_now_iso
from know_tyi.ingest.chunker import Section, make_summary, split_sections_into_chunks
from know_tyi.queue.events import EventBus


class TaskManager:
    """Coordinates task leasing, completion side-effects, human-in-the-loop escalation, and SSE events."""

    def __init__(self, db: Database, event_bus: EventBus, default_lease_seconds: int = 180):
        self.db = db
        self.events = event_bus
        self.default_lease_seconds = default_lease_seconds

    def enqueue(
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
        task = self.db.create_task(
            task_type=task_type,
            execution_target=execution_target,
            priority=priority,
            batch_id=batch_id,
            item_id=item_id,
            qa_id=qa_id,
            payload=payload,
            max_attempts=max_attempts,
        )
        self.events.publish("task.created", task)
        return task

    def _notify_batch(self, batch_id: str | None) -> None:
        if not batch_id:
            return
        updated_batch = self.db.recompute_batch_progress(batch_id)
        if updated_batch:
            self.events.publish("batch.updated", updated_batch)

    def claim(
        self,
        *,
        worker_id: str,
        worker_kind: str,
        execution_targets: list[str],
        task_types: list[str] | None = None,
        lease_seconds: int | None = None,
        session_id: str = "",
        session_title: str = "",
        lane: str = "all",
    ) -> dict[str, Any] | None:
        task = self.db.claim_next_task(
            worker_id=worker_id,
            worker_kind=worker_kind,
            execution_targets=execution_targets,
            task_types=task_types,
            lease_seconds=lease_seconds or self.default_lease_seconds,
            session_id=session_id,
            session_title=session_title,
            lane=lane,
        )
        if task:
            self.events.publish("task.updated", task)
        return task

    def mark_running(self, task_id: str, message: str = "", worker_id: str = "", session_id: str = "", session_title: str = "") -> dict[str, Any] | None:
        now = utc_now_iso()
        lease_until = future_iso(self.default_lease_seconds)
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            conn.execute(
                """
                UPDATE tasks
                SET status = 'running',
                    heartbeat_at = ?,
                    lease_expires_at = ?,
                    assigned_worker = CASE WHEN ? != '' THEN ? ELSE assigned_worker END,
                    session_id = CASE WHEN ? != '' THEN ? ELSE session_id END,
                    session_title = CASE WHEN ? != '' THEN ? ELSE session_title END
                WHERE id = ?
                """,
                (now, lease_until, worker_id, worker_id, session_id, session_id, session_title, session_title, task_id),
            )
            if message:
                self.db.append_task_event(task_id, "running", message, conn=conn)
        task = self.db.get_task(task_id)
        if task:
            self.events.publish("task.updated", task)
        return task

    def heartbeat(
        self,
        task_id: str,
        *,
        worker_id: str = "",
        message: str = "",
        session_id: str = "",
        session_title: str = "",
        lease_seconds: int | None = None,
    ) -> dict[str, Any] | None:
        now = utc_now_iso()
        lease_until = future_iso(lease_seconds or self.default_lease_seconds)
        with self.db.transaction(immediate=True) as conn:
            row = conn.execute("SELECT status FROM tasks WHERE id = ?", (task_id,)).fetchone()
            if row is None:
                return None
            new_status = "running" if row["status"] == "leased" else row["status"]
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    heartbeat_at = ?,
                    lease_expires_at = ?,
                    assigned_worker = CASE WHEN ? != '' THEN ? ELSE assigned_worker END,
                    session_id = CASE WHEN ? != '' THEN ? ELSE session_id END,
                    session_title = CASE WHEN ? != '' THEN ? ELSE session_title END
                WHERE id = ?
                """,
                (new_status, now, lease_until, worker_id, worker_id, session_id, session_id, session_title, session_title, task_id),
            )
            if message:
                self.db.append_task_event(task_id, "heartbeat", message, {"worker_id": worker_id}, conn=conn)
        task = self.db.get_task(task_id)
        if task:
            self.events.publish("task.updated", task)
        return task

    def complete(self, task_id: str, result: dict[str, Any], worker_id: str = "") -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None
        task_type = row["task_type"]
        item_id = row["item_id"]
        qa_id = row["qa_id"]
        now = utc_now_iso()

        # Apply domain side effects before marking task completed.
        if task_type == "qa" and qa_id:
            self._apply_qa_result(qa_id, result, worker_id or row["assigned_worker"], row["session_id"])
        elif task_type in {"ingest_file", "ingest_url", "media_analyze", "reindex"} and item_id:
            self._apply_ingest_result(item_id, task_type, result)

        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'completed',
                    result_json = ?,
                    error_message = '',
                    human_prompt = '',
                    lease_expires_at = NULL,
                    heartbeat_at = ?,
                    completed_at = ?,
                    assigned_worker = CASE WHEN ? != '' THEN ? ELSE assigned_worker END
                WHERE id = ?
                """,
                (json_dumps(result), now, now, worker_id, worker_id, task_id),
            )
            self.db.append_task_event(
                task_id,
                "completed",
                result.get("event_message") or f"Completed by {worker_id or row['assigned_worker'] or 'worker'}",
                {"worker_pid": result.get("worker_pid"), "engine_used": result.get("engine_used")},
                conn=conn,
            )

        updated = self.db.get_task(task_id)
        if updated:
            self.events.publish("task.updated", updated)
            self._notify_batch(updated.get("batch_id"))
        return updated

    def _apply_qa_result(self, qa_id: str, result: dict[str, Any], worker_id: str, session_id: str) -> None:
        answer = str(result.get("answer_markdown") or result.get("answer") or "").strip()
        citations = result.get("citations") or []
        worker_info = {
            "worker_id": worker_id,
            "session_id": session_id or result.get("session_id", ""),
            "engine_used": result.get("engine_used", "agent"),
            "worker_pid": result.get("worker_pid"),
        }
        updated_qa = self.db.update_qa_session(
            qa_id,
            status="completed",
            answer_markdown=answer or "（已完成，但未返回正文内容。）",
            citations=citations,
            worker_info=worker_info,
            completed_at=utc_now_iso(),
        )
        if updated_qa:
            self.events.publish("qa.updated", updated_qa)

    def _apply_ingest_result(self, item_id: str, task_type: str, result: dict[str, Any]) -> None:
        item_row = self.db.get_item_row(item_id)
        if item_row is None:
            return
        existing_meta = json_loads(item_row["metadata_json"], {})
        incoming_meta = result.get("metadata") or {}
        merged_meta = {**existing_meta, **incoming_meta}

        if task_type == "media_analyze":
            analysis_text = str(
                result.get("extracted_text") or result.get("transcript") or result.get("raw_text") or ""
            ).strip()
            existing_raw = item_row["raw_text"] or ""
            combined = f"{existing_raw}\n\n## Agent 多模态解析\n{analysis_text}".strip() if analysis_text else existing_raw
            title = str(result.get("title") or item_row["title"])
            chunks = split_sections_into_chunks(
                [Section(heading="Agent 多模态解析", locator="media:analysis", text=combined)]
            )
            self.db.replace_item_chunks(item_id, title, chunks)
            merged_meta["agent_enriched"] = True
            updated = self.db.update_item(
                item_id,
                title=title,
                raw_text=combined,
                summary=str(result.get("summary") or make_summary(combined)),
                metadata=merged_meta,
                status="ready",
                error_message="",
            )
            if updated:
                self.events.publish("item.updated", updated)
            return

        title = str(result.get("title") or item_row["title"])
        raw_text = str(result.get("raw_text") or result.get("extracted_text") or item_row["raw_text"] or "")
        chunks = result.get("chunks")
        if not chunks and raw_text.strip():
            locator = f"url:{item_row['source_uri'][:40]}" if item_row["source_type"] in {"url", "auth_url"} else "section:1"
            chunks = split_sections_into_chunks([Section(heading=title, locator=locator, text=raw_text)])
        elif not chunks:
            chunks = []

        self.db.replace_item_chunks(item_id, title, chunks)
        summary = str(result.get("summary") or make_summary(raw_text))
        update_fields: dict[str, Any] = {
            "title": title,
            "raw_text": raw_text,
            "summary": summary,
            "metadata": merged_meta,
            "status": "ready",
            "error_message": "",
        }
        if result.get("mime_type"):
            update_fields["mime_type"] = str(result["mime_type"])
        if result.get("media_kind"):
            update_fields["media_kind"] = str(result["media_kind"])
        if result.get("source_type"):
            update_fields["source_type"] = str(result["source_type"])
        updated = self.db.update_item(item_id, **update_fields)
        if updated:
            self.events.publish("item.updated", updated)

    def mark_needs_human(
        self,
        task_id: str,
        prompt: str,
        *,
        worker_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'needs_human',
                    human_prompt = ?,
                    lease_expires_at = NULL,
                    heartbeat_at = ?,
                    assigned_worker = CASE WHEN ? != '' THEN ? ELSE assigned_worker END
                WHERE id = ?
                """,
                (prompt, now, worker_id, worker_id, task_id),
            )
            self.db.append_task_event(task_id, "needs_human", prompt, metadata or {}, conn=conn)
        if row["item_id"]:
            item_row = self.db.get_item_row(row["item_id"])
            if item_row:
                merged_meta = {**json_loads(item_row["metadata_json"], {}), **(metadata or {}), "needs_human_prompt": prompt}
                updated_item = self.db.update_item(
                    row["item_id"],
                    status="needs_human",
                    metadata=merged_meta,
                    error_message=prompt,
                )
                if updated_item:
                    self.events.publish("item.updated", updated_item)
        updated = self.db.get_task(task_id)
        if updated:
            self.events.publish("task.updated", updated)
            self._notify_batch(updated.get("batch_id"))
        return updated

    def resume_from_human(
        self,
        task_id: str,
        *,
        note: str = "",
        override_content: str | None = None,
        override_title: str | None = None,
        capture_mode: str | None = None,
    ) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None

        # If user pasted snapshot content directly, finish immediately without waiting for another crawl.
        if override_content and override_content.strip():
            title = (override_title or "").strip()
            if not title and row["item_id"]:
                it = self.db.get_item_row(row["item_id"])
                title = it["title"] if it else "快照导入内容"
            return self.complete(
                task_id,
                {
                    "title": title or "快照导入内容",
                    "raw_text": override_content.strip(),
                    "event_message": f"User resolved via snapshot paste: {note}".strip(),
                    "metadata": {"resolved_by": "human_snapshot"},
                },
                worker_id="human-snapshot",
            )

        payload = json_loads(row["payload_json"], {})
        if capture_mode:
            payload["capture_mode"] = capture_mode
        if note:
            payload["human_note"] = note
        new_target = "agent" if capture_mode == "agent_browser" else row["execution_target"]
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'queued',
                    execution_target = ?,
                    payload_json = ?,
                    human_prompt = '',
                    error_message = '',
                    lease_expires_at = NULL,
                    heartbeat_at = ?
                WHERE id = ?
                """,
                (new_target, json_dumps(payload), utc_now_iso(), task_id),
            )
            self.db.append_task_event(task_id, "resumed", note or "Resumed by user", {"capture_mode": capture_mode}, conn=conn)
        if row["item_id"]:
            updated_item = self.db.update_item(row["item_id"], status="pending", error_message="")
            if updated_item:
                self.events.publish("item.updated", updated_item)
        updated = self.db.get_task(task_id)
        if updated:
            self.events.publish("task.updated", updated)
        return updated

    def fail(self, task_id: str, error: str, *, worker_id: str = "", retryable: bool = True) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None
        now = utc_now_iso()
        can_retry = retryable and int(row["attempts"]) < int(row["max_attempts"])
        new_status = "queued" if can_retry else "failed"
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = ?,
                    error_message = ?,
                    lease_expires_at = NULL,
                    heartbeat_at = ?,
                    completed_at = CASE WHEN ? = 'failed' THEN ? ELSE completed_at END
                WHERE id = ?
                """,
                (new_status, error, now, new_status, now, task_id),
            )
            self.db.append_task_event(
                task_id,
                "requeued" if can_retry else "failed",
                error,
                {"worker_id": worker_id, "attempts": row["attempts"]},
                conn=conn,
            )
        if new_status == "failed":
            if row["item_id"]:
                updated_item = self.db.update_item(row["item_id"], status="error", error_message=error)
                if updated_item:
                    self.events.publish("item.updated", updated_item)
            if row["qa_id"]:
                updated_qa = self.db.update_qa_session(
                    row["qa_id"],
                    status="failed",
                    answer_markdown=f"问答任务执行失败：{error}",
                    completed_at=now,
                )
                if updated_qa:
                    self.events.publish("qa.updated", updated_qa)
        updated = self.db.get_task(task_id)
        if updated:
            self.events.publish("task.updated", updated)
            self._notify_batch(updated.get("batch_id"))
        return updated

    def retry(self, task_id: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'queued',
                    attempts = 0,
                    error_message = '',
                    human_prompt = '',
                    lease_expires_at = NULL,
                    completed_at = NULL
                WHERE id = ?
                """,
                (task_id,),
            )
            self.db.append_task_event(task_id, "retried", "Manually requeued", conn=conn)
        if row["item_id"]:
            updated_item = self.db.update_item(row["item_id"], status="pending", error_message="")
            if updated_item:
                self.events.publish("item.updated", updated_item)
        updated = self.db.get_task(task_id)
        if updated:
            self.events.publish("task.updated", updated)
        return updated

    def cancel(self, task_id: str) -> dict[str, Any] | None:
        row = self.db.query_one("SELECT id FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None
        now = utc_now_iso()
        with self.db.transaction(immediate=True) as conn:
            conn.execute(
                """
                UPDATE tasks
                SET status = 'cancelled',
                    lease_expires_at = NULL,
                    completed_at = ?
                WHERE id = ?
                """,
                (now, task_id),
            )
            self.db.append_task_event(task_id, "cancelled", "Cancelled by user", conn=conn)
        updated = self.db.get_task(task_id)
        if updated:
            self.events.publish("task.updated", updated)
            self._notify_batch(updated.get("batch_id"))
        return updated

    def reap_expired_leases(self) -> int:
        now_dt = datetime.now(UTC)
        rows = self.db.query_all(
            "SELECT id, attempts, max_attempts, lease_expires_at FROM tasks WHERE status IN ('leased', 'running') AND lease_expires_at IS NOT NULL"
        )
        reaped = 0
        for row in rows:
            try:
                exp = datetime.fromisoformat(row["lease_expires_at"])
            except Exception:
                continue
            if exp <= now_dt:
                self.fail(row["id"], "Task lease expired before completion", retryable=True)
                reaped += 1
        return reaped
