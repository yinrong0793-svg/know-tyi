"""Multi-subsession Antigravity bridge consuming KnowTyi agent tasks concurrently."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from know_tyi.integrations.antigravity.client import WORK_TAG, AntigravityClient

logger = logging.getLogger(__name__)


@dataclass
class ActiveSession:
    task_id: str
    task_type: str
    conversation_id: str
    title: str


def build_worker_prompt(api_url: str, task: dict[str, Any], api_token: str = "") -> str:
    """Build a concise, self-contained task prompt with exact REST callback contract."""
    tid = task["id"]
    t_type = task["task_type"]
    payload = task.get("payload") or {}
    auth_header = f' -H "Authorization: Bearer {api_token}"' if api_token else ""
    complete_url = f"{api_url}/api/v1/tasks/{tid}/complete"
    needs_human_url = f"{api_url}/api/v1/tasks/{tid}/needs-human"
    fail_url = f"{api_url}/api/v1/tasks/{tid}/fail"

    lines = [
        f"You are an isolated `{WORK_TAG}` worker sub-session processing KnowTyi task `{tid}` (`{t_type}`).",
        "Complete ONLY this single task and call the KnowTyi callback API when done. Do NOT touch `know-dev` code.",
        "",
        "## Task Payload",
        "```json",
        json.dumps(payload, ensure_ascii=False, indent=2),
        "```",
        "",
    ]

    if t_type == "qa":
        question = payload.get("question", "")
        hits = payload.get("candidate_hits") or []
        lines.extend(
            [
                f"## Question\n{question}",
                "",
                "## Instructions",
                f"1. Read candidate evidence below (or query `{api_url}/api/v1/search?q=...` for more context).",
                "2. Write a concise, accurate, strictly grounded Markdown answer with numbered inline citations `[1]`, `[2]` matching the returned `citations` list.",
                "3. Never fabricate facts. If evidence is insufficient, say so explicitly.",
                f"4. POST result JSON to `{complete_url}`{auth_header} with schema:",
                '   `{"worker_id":"antigravity-worker","result":{"answer_markdown":"...","citations":[{"index":1,"item_id":"...","chunk_id":"...","item_title":"...","source_type":"...","source_uri":"...","locator":"...","verbatim_excerpt":"...","score":0.0}],"engine_used":"antigravity"}}`',
            ]
        )
        if hits:
            lines.extend(["", "## Candidate Evidence"])
            for idx, h in enumerate(hits, start=1):
                lines.append(
                    f"[{idx}] item_id={h.get('item_id')} chunk_id={h.get('chunk_id')} title={h.get('item_title')} locator={h.get('locator')}\n"
                    f"    {h.get('verbatim_excerpt', '')}"
                )
    elif t_type == "ingest_url":
        url = payload.get("url", "")
        lines.extend(
            [
                f"## Target URL\n{url}",
                "",
                "## Instructions",
                "1. Use the built-in `browser` subagent to open and inspect the URL (never launch desktop Chrome, never bypass CAPTCHAs).",
                f"2. If login, MFA, QR scan, or CAPTCHA blocks access, call POST `{needs_human_url}` with `{{\"prompt\":\"请完成登录或验证后点击重试\"}}` and stop cleanly.",
                f"3. If readable content is obtained, POST `{complete_url}` with `{{\"worker_id\":\"antigravity-worker\",\"result\":{{\"title\":\"...\",\"raw_text\":\"...\",\"metadata\":{{\"final_url\":\"...\",\"captured_via\":\"antigravity_browser\"}}}}}}`.",
            ]
        )
    elif t_type == "media_analyze":
        lines.extend(
            [
                "## Instructions",
                "1. Inspect the media file at `file_path` using `read_file` (image/audio/video/PDF supported).",
                "2. Extract concise OCR text, visual description, or audio/video summary.",
                f"3. POST `{complete_url}` with `{{\"worker_id\":\"antigravity-worker\",\"result\":{{\"extracted_text\":\"...\",\"summary\":\"...\"}}}}`.",
            ]
        )
    else:
        lines.extend(
            [
                "## Instructions",
                f"Execute the task described in the JSON payload above, then POST `{complete_url}` with `{{\"worker_id\":\"antigravity-worker\",\"result\":{{\"output\":\"...\"}}}}`.",
            ]
        )

    lines.extend(
        [
            "",
            f"If an unrecoverable error occurs, POST `{fail_url}` with `{{\"error\":\"<reason>\",\"retryable\":false}}`.",
            "After posting the callback, reply briefly with the task ID and status.",
        ]
    )
    return "\n".join(lines)


class AntigravityBridge:
    """Watches KnowTyi agent queue via SSE+polling and dispatches concurrent Antigravity worker sub-sessions."""

    def __init__(
        self,
        *,
        api_url: str,
        client: AntigravityClient,
        api_token: str = "",
        max_concurrent_sessions: int = 3,
        model: str = "flash",
        poll_interval: float = 3.0,
        worker_id: str | None = None,
        registry_path: Path | None = None,
    ):
        self.api_url = api_url.rstrip("/")
        self.client = client
        self.api_token = api_token
        self.max_concurrent_sessions = max(1, max_concurrent_sessions)
        self.model = model
        self.poll_interval = poll_interval
        self.worker_id = worker_id or f"agy-bridge-{os.getpid()}"
        self.registry_path = registry_path
        self.active: dict[str, ActiveSession] = {}
        self._stop = asyncio.Event()
        self._wake = asyncio.Event()
        self._headers = {"Authorization": f"Bearer {api_token}"} if api_token else {}

    def _http(self, timeout: float = 15.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(timeout=timeout, headers=self._headers, trust_env=False)

    async def register_and_heartbeat(self, status: str = "online") -> None:
        meta = {
            "antigravity_connected": self.client.is_configured,
            "active_sessions": len(self.active),
            "active_session_ids": [s.conversation_id for s in self.active.values()],
            "max_sessions": self.max_concurrent_sessions,
            "model": self.model,
        }
        async with self._http() as http:
            await http.post(
                f"{self.api_url}/api/v1/workers/register",
                json={
                    "worker_id": self.worker_id,
                    "worker_name": f"Antigravity Bridge ({WORK_TAG})",
                    "worker_kind": "antigravity_bridge",
                    "role": WORK_TAG,
                    "pid": os.getpid(),
                    "capabilities": ["qa", "ingest_url", "media_analyze", "custom"],
                    "max_concurrency": self.max_concurrent_sessions,
                    "metadata": meta,
                },
            )
            if status != "online":
                await http.post(
                    f"{self.api_url}/api/v1/workers/{self.worker_id}/heartbeat",
                    json={"status": status, "metadata": meta},
                )

    async def _reconcile_active(self) -> None:
        if not self.active:
            return
        async with self._http() as http:
            for tid, sess in list(self.active.items()):
                try:
                    resp = await http.get(f"{self.api_url}/api/v1/tasks/{tid}")
                    if resp.status_code == 200:
                        payload = resp.json()
                        t_status = (payload.get("task") or payload).get("status", "")
                        if t_status in {"completed", "failed", "cancelled", "needs_human", "queued"}:
                            self.active.pop(tid, None)
                            self.client.record_worker_session(tid, sess.conversation_id, sess.title, status=t_status)
                            continue
                except Exception:
                    pass
                # Also check Antigravity conversation runState if HTTP API available
                if self.client.has_http_api and sess.conversation_id:
                    try:
                        conv = await asyncio.to_thread(self.client.get_conversation, sess.conversation_id)
                        run_state = (conv.get("state") or {}).get("runState", "")
                        if run_state == "RUN_STATE_IDLE":
                            # Give the task status endpoint one cycle to reflect callback before freeing slot
                            resp2 = await http.get(f"{self.api_url}/api/v1/tasks/{tid}")
                            if resp2.status_code == 200:
                                payload2 = resp2.json()
                                st = (payload2.get("task") or payload2).get("status", "")
                                if st in {"leased", "running"}:
                                    # Wait gracefully or mark idle observation
                                    self.client.record_worker_session(tid, sess.conversation_id, sess.title, status="idle")
                    except Exception:
                        pass

    async def dispatch_once(self) -> int:
        """Attempt to claim and dispatch queued agent tasks up to max_concurrent_sessions."""
        if not self.client.is_configured:
            return 0
        await self._reconcile_active()
        dispatched = 0
        async with self._http() as http:
            while len(self.active) < self.max_concurrent_sessions:
                claim_resp = await http.post(
                    f"{self.api_url}/api/v1/tasks/claim",
                    json={
                        "worker_id": self.worker_id,
                        "worker_kind": "antigravity_bridge",
                        "execution_targets": ["agent"],
                        "task_types": ["qa", "ingest_url", "media_analyze", "custom"],
                        "lease_seconds": 300,
                    },
                )
                if claim_resp.status_code != 200:
                    break
                task = claim_resp.json().get("task")
                if not task:
                    break
                tid = task["id"]
                t_type = task["task_type"]
                short_id = tid[-6:]
                title = f"{WORK_TAG} [{t_type}:{short_id}]"
                prompt = build_worker_prompt(self.api_url, task, self.api_token)
                try:
                    conv = await asyncio.to_thread(
                        self.client.create_conversation,
                        title=title,
                        prompt=prompt,
                        model=self.model,
                        tags=[WORK_TAG, "know-tyi-worker", f"task:{tid}"],
                    )
                    conv_id = str(conv.get("id", ""))
                    self.active[tid] = ActiveSession(
                        task_id=tid,
                        task_type=t_type,
                        conversation_id=conv_id,
                        title=title,
                    )
                    self.client.record_worker_session(tid, conv_id, title, status="running")
                    await http.post(
                        f"{self.api_url}/api/v1/tasks/{tid}/heartbeat",
                        json={
                            "worker_id": self.worker_id,
                            "message": f"Dispatched to Antigravity sub-session {title}",
                            "session_id": conv_id,
                            "session_title": title,
                            "lease_seconds": 300,
                        },
                    )
                    dispatched += 1
                    logger.info("Dispatched task %s (%s) -> session %s", tid, t_type, conv_id)
                except Exception as exc:
                    logger.exception("Failed to spawn Antigravity session for task %s: %s", tid, exc)
                    await http.post(
                        f"{self.api_url}/api/v1/tasks/{tid}/fail",
                        json={
                            "worker_id": self.worker_id,
                            "error": f"Bridge spawn failed: {exc}",
                            "retryable": True,
                        },
                    )
                    break
        return dispatched

    async def _sse_listener(self) -> None:
        while not self._stop.is_set():
            try:
                async with httpx.AsyncClient(timeout=None, headers=self._headers, trust_env=False) as client:
                    async with client.stream("GET", f"{self.api_url}/api/v1/events/stream") as resp:
                        async for line in resp.aiter_lines():
                            if self._stop.is_set():
                                return
                            if line.startswith("event: task.created") or line.startswith("event: task.updated"):
                                self._wake.set()
            except asyncio.CancelledError:
                return
            except Exception:
                await asyncio.sleep(2.0)

    async def run(self) -> None:
        sse_task = asyncio.create_task(self._sse_listener(), name="know-tyi-bridge-sse")
        try:
            while not self._stop.is_set():
                try:
                    status = "busy" if self.active else ("online" if self.client.is_configured else "disconnected")
                    await self.register_and_heartbeat(status=status)
                    await self.dispatch_once()
                except Exception as exc:
                    logger.warning("Bridge cycle warning: %s", exc)
                self._wake.clear()
                try:
                    await asyncio.wait_for(self._wake.wait(), timeout=self.poll_interval)
                except TimeoutError:
                    pass
        finally:
            sse_task.cancel()
            try:
                await sse_task
            except asyncio.CancelledError:
                pass
            try:
                await self.register_and_heartbeat(status="offline")
            except Exception:
                pass

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
