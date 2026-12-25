"""Dual-lane ProcessPoolExecutor isolating interactive Q&A/uploads from giant bulk imports."""

from __future__ import annotations

import asyncio
import logging
import os
from concurrent.futures import ProcessPoolExecutor
from typing import Any

from know_tyi.config import Settings
from know_tyi.db import Database, json_loads
from know_tyi.qa.synthesizer import synthesize_llm_answer, synthesize_local_answer
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.search import hybrid_search
from know_tyi.workers.tasks_exec import run_file_extract_job, run_url_fetch_job

logger = logging.getLogger(__name__)


class LocalWorkerPool:
    """Runs separate interactive and bulk OS worker pools with parent-writer SQLite discipline."""

    def __init__(
        self,
        *,
        db: Database,
        task_manager: TaskManager,
        event_bus: EventBus,
        settings: Settings,
        max_workers: int | None = None,
        bulk_workers: int | None = None,
    ):
        self.db = db
        self.tasks = task_manager
        self.events = event_bus
        self.settings = settings
        self.max_workers = max_workers or settings.local_workers
        self.bulk_workers = bulk_workers or settings.bulk_workers

        pid = os.getpid()
        self.worker_id = f"local-interactive-{pid}"
        self.bulk_worker_id = f"local-bulk-{pid}"

        self._interactive_executor: ProcessPoolExecutor | None = None
        self._bulk_executor: ProcessPoolExecutor | None = None
        self._stop_event = asyncio.Event()
        self._interactive_supervisor: asyncio.Task[None] | None = None
        self._bulk_supervisor: asyncio.Task[None] | None = None
        self._interactive_inflight: set[asyncio.Task[None]] = set()
        self._bulk_inflight: set[asyncio.Task[None]] = set()
        self._interactive_child_pids: set[int] = set()
        self._bulk_child_pids: set[int] = set()
        self._reap_counter = 0

    async def start(self) -> None:
        if self._interactive_supervisor is not None:
            return
        self._stop_event.clear()
        self._interactive_executor = ProcessPoolExecutor(max_workers=self.max_workers)
        self._bulk_executor = ProcessPoolExecutor(max_workers=self.bulk_workers)
        self._register_lane(lane="interactive", status="online")
        self._register_lane(lane="bulk", status="online")
        self._interactive_supervisor = asyncio.create_task(
            self._run_lane_loop("interactive"), name="know-tyi-interactive-pool"
        )
        self._bulk_supervisor = asyncio.create_task(
            self._run_lane_loop("bulk"), name="know-tyi-bulk-pool"
        )

    async def stop(self) -> None:
        self._stop_event.set()
        for sup in (self._interactive_supervisor, self._bulk_supervisor):
            if sup:
                sup.cancel()
                try:
                    await sup
                except asyncio.CancelledError:
                    pass
        self._interactive_supervisor = None
        self._bulk_supervisor = None

        all_inflight = list(self._interactive_inflight) + list(self._bulk_inflight)
        for job in all_inflight:
            job.cancel()
        if all_inflight:
            await asyncio.gather(*all_inflight, return_exceptions=True)
        self._interactive_inflight.clear()
        self._bulk_inflight.clear()

        for ex in (self._interactive_executor, self._bulk_executor):
            if ex:
                ex.shutdown(wait=False, cancel_futures=True)
        self._interactive_executor = None
        self._bulk_executor = None

        self.db.heartbeat_worker(self.worker_id, status="offline", current_task_id=None)
        self.db.heartbeat_worker(self.bulk_worker_id, status="offline", current_task_id=None)

    def _register_lane(self, *, lane: str, status: str) -> None:
        if lane == "interactive":
            wid = self.worker_id
            wname = f"本地交互进程池 ({self.max_workers} 进程)"
            caps = ["qa_local", "ingest_file", "ingest_url", "reindex"]
            max_c = self.max_workers
            pids = sorted(self._interactive_child_pids)
            inflight = len(self._interactive_inflight)
        else:
            wid = self.bulk_worker_id
            wname = f"批量导入进程池 ({self.bulk_workers} 进程)"
            caps = ["bulk_ingest_file", "bulk_ingest_url"]
            max_c = self.bulk_workers
            pids = sorted(self._bulk_child_pids)
            inflight = len(self._bulk_inflight)
        worker = self.db.upsert_worker(
            worker_id=wid,
            worker_name=wname,
            worker_kind="local_pool",
            role=lane,
            pid=os.getpid(),
            capabilities=caps,
            status=status,
            max_concurrency=max_c,
            metadata={"lane": lane, "child_pids": pids, "inflight": inflight},
        )
        self.events.publish("worker.updated", worker)

    def telemetry(self) -> dict[str, Any]:
        return {
            "interactive_workers": self.max_workers,
            "bulk_workers": self.bulk_workers,
            "interactive_inflight": len(self._interactive_inflight),
            "bulk_inflight": len(self._bulk_inflight),
            "interactive_child_pids": sorted(self._interactive_child_pids),
            "bulk_child_pids": sorted(self._bulk_child_pids),
        }

    async def _run_lane_loop(self, lane: str) -> None:
        loop = asyncio.get_running_loop()
        is_bulk = lane == "bulk"
        wid = self.bulk_worker_id if is_bulk else self.worker_id
        limit = self.bulk_workers if is_bulk else self.max_workers
        inflight = self._bulk_inflight if is_bulk else self._interactive_inflight
        task_types = ["ingest_file", "ingest_url"] if is_bulk else ["ingest_file", "ingest_url", "qa", "reindex"]
        sleep_s = 0.2 if not is_bulk else 0.35

        while not self._stop_event.is_set():
            try:
                if not is_bulk:
                    self._reap_counter += 1
                    if self._reap_counter % 20 == 0:
                        self.tasks.reap_expired_leases()

                pids = sorted(self._bulk_child_pids if is_bulk else self._interactive_child_pids)
                self.db.heartbeat_worker(
                    wid,
                    status="busy" if inflight else "online",
                    metadata={"lane": lane, "child_pids": pids, "inflight": len(inflight)},
                )

                while len(inflight) < limit:
                    task = self.tasks.claim(
                        worker_id=wid,
                        worker_kind="local_pool",
                        execution_targets=["local", "any"],
                        task_types=task_types,
                        lease_seconds=self.settings.lease_seconds,
                        lane=lane,
                    )
                    if task is None:
                        break
                    job = loop.create_task(self._process_task(task, lane=lane))
                    inflight.add(job)
                    job.add_done_callback(inflight.discard)

            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.exception("LocalWorkerPool(%s) supervisor error: %s", lane, exc)

            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=sleep_s)
            except TimeoutError:
                pass

    async def _process_task(self, task: dict[str, Any], *, lane: str) -> None:
        tid = task["id"]
        t_type = task["task_type"]
        payload: dict[str, Any] = task.get("payload") or {}
        loop = asyncio.get_running_loop()
        is_bulk = lane == "bulk"
        wid = self.bulk_worker_id if is_bulk else self.worker_id
        executor = self._bulk_executor if is_bulk else self._interactive_executor
        pid_set = self._bulk_child_pids if is_bulk else self._interactive_child_pids

        self.tasks.mark_running(tid, message=f"Executing {t_type} in {lane} pool", worker_id=wid)

        try:
            if t_type == "ingest_file":
                if executor is None:
                    raise RuntimeError(f"{lane} executor not initialized")
                result = await loop.run_in_executor(
                    executor,
                    run_file_extract_job,
                    payload["file_path"],
                    payload["filename"],
                    payload.get("mime_type", ""),
                    str(self.settings.thumbs_dir),
                    payload.get("sha256", ""),
                )
                pid = result.get("worker_pid")
                if pid:
                    pid_set.add(int(pid))
                result["event_message"] = f"Parsed {payload['filename']} in {lane} PID {pid}"
                self.tasks.complete(tid, result, worker_id=wid)
                if (not is_bulk) and result.get("needs_agent_enrichment") and task.get("item_id"):
                    self.tasks.enqueue(
                        task_type="media_analyze",
                        execution_target="agent",
                        priority=6,
                        item_id=task["item_id"],
                        payload={
                            "filename": payload["filename"],
                            "file_path": payload["file_path"],
                            "media_kind": result.get("media_kind"),
                            "mime_type": result.get("mime_type"),
                        },
                    )
            elif t_type == "ingest_url":
                if executor is None:
                    raise RuntimeError(f"{lane} executor not initialized")
                url = payload["url"]
                headers = payload.get("custom_headers") or None
                result = await loop.run_in_executor(
                    executor,
                    run_url_fetch_job,
                    url,
                    headers,
                    20.0,
                )
                pid = result.get("worker_pid")
                if pid:
                    pid_set.add(int(pid))
                if result.get("auth_required"):
                    prompt = (
                        f"{result.get('reason', '目标页面需要登录权限。')}\n"
                        "可在任务卡片中改派「Antigravity 浏览器采集」，或登录后直接粘贴网页正文快照导入。"
                    )
                    self.tasks.mark_needs_human(
                        tid,
                        prompt,
                        worker_id=wid,
                        metadata={
                            "final_url": result.get("final_url", url),
                            "http_status": result.get("status_code"),
                            "auth_required": True,
                            "worker_pid": pid,
                        },
                    )
                else:
                    result["event_message"] = f"Fetched URL in {lane} PID {pid}"
                    self.tasks.complete(tid, result, worker_id=wid)
            elif t_type == "reindex":
                item_id = task.get("item_id")
                if not item_id:
                    raise ValueError("Missing item_id for reindex task")
                row = self.db.get_item_row(item_id)
                if row is None:
                    raise ValueError(f"Item {item_id} not found")
                if row["blob_path"] and os.path.exists(row["blob_path"]) and executor is not None:
                    orig_name = json_loads(row["metadata_json"], {}).get("filename") or row["title"]
                    result = await loop.run_in_executor(
                        executor,
                        run_file_extract_job,
                        row["blob_path"],
                        orig_name,
                        row["mime_type"],
                        str(self.settings.thumbs_dir),
                        row["blob_sha256"],
                    )
                    pid = result.get("worker_pid")
                    if pid:
                        pid_set.add(int(pid))
                    result["event_message"] = f"Reindexed blob in {lane} PID {pid}"
                else:
                    result = {"title": row["title"], "raw_text": row["raw_text"], "event_message": "Reindexed text item"}
                self.tasks.complete(tid, result, worker_id=wid)
            elif t_type == "qa":
                question = payload.get("question", "")
                collection_id = payload.get("collection_id")
                top_k = int(payload.get("top_k", 6))
                item_ids = payload.get("item_ids")
                engine = payload.get("engine", "local")
                hits = hybrid_search(
                    self.db,
                    question,
                    collection_id=collection_id,
                    item_ids=item_ids,
                    limit=top_k,
                )
                if engine == "llm_api" or (
                    engine == "auto" and self.settings.llm_base_url and self.settings.llm_api_key
                ):
                    result = await asyncio.to_thread(synthesize_llm_answer, question, hits, self.settings)
                else:
                    result = synthesize_local_answer(question, hits)
                result["worker_pid"] = os.getpid()
                result["event_message"] = f"QA answered via {result['engine_used']} ({len(hits)} hits)"
                self.tasks.complete(tid, result, worker_id=wid)
            else:
                self.tasks.fail(tid, f"Unsupported local task type: {t_type}", worker_id=wid, retryable=False)
        except Exception as exc:
            logger.exception("Local worker(%s) failed task %s: %s", lane, tid, exc)
            self.tasks.fail(tid, str(exc), worker_id=wid, retryable=True)
