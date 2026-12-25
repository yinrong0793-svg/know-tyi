"""Antigravity ConversationService HTTP+JSON client and runtime session registry."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

WORK_TAG = "know-tyi-work"
DEV_TAG = "know-dev"


def load_session_registry(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {
            "coordinator_conversation_id": "",
            "coordinator_title": WORK_TAG,
            "dev_conversation_id": "",
            "dev_title": DEV_TAG,
            "project_id": "",
            "worker_sessions": {},
            "updated_at": "",
        }
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            data.setdefault("worker_sessions", {})
            return data
    except Exception:
        pass
    return {
        "coordinator_conversation_id": "",
        "coordinator_title": WORK_TAG,
        "dev_conversation_id": "",
        "dev_title": DEV_TAG,
        "project_id": "",
        "worker_sessions": {},
        "updated_at": "",
    }


def save_session_registry(path: Path, registry: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    registry["updated_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    path.write_text(json.dumps(registry, ensure_ascii=False, indent=2), encoding="utf-8")


class AntigravityClient:
    """Thin client over Antigravity local ConversationService with agentapi CLI fallback."""

    def __init__(
        self,
        *,
        ls_address: str | None = None,
        csrf_token: str | None = None,
        project_id: str | None = None,
        registry_path: Path | None = None,
        timeout: float = 15.0,
    ):
        self.ls_address = (ls_address if ls_address is not None else os.environ.get("ANTIGRAVITY_LS_ADDRESS", "")).strip()
        self.csrf_token = (csrf_token if csrf_token is not None else os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "")).strip()
        self.project_id = (project_id if project_id is not None else os.environ.get("ANTIGRAVITY_PROJECT_ID", "")).strip()
        self.registry_path = registry_path
        self.timeout = timeout

    @property
    def has_http_api(self) -> bool:
        return bool(self.ls_address and self.csrf_token)

    @property
    def has_agentapi(self) -> bool:
        return shutil.which("agentapi") is not None

    @property
    def is_configured(self) -> bool:
        return self.has_http_api or self.has_agentapi

    def _call(self, method: str, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.has_http_api:
            raise RuntimeError("ANTIGRAVITY_LS_ADDRESS or ANTIGRAVITY_CSRF_TOKEN is not set")
        url = f"http://{self.ls_address}/product.v1.ConversationService/{method}"
        headers = {
            "Content-Type": "application/json",
            "Connect-Protocol-Version": "1",
            "x-antigravity-csrf-token": self.csrf_token,
        }
        with httpx.Client(timeout=self.timeout, trust_env=False) as client:
            resp = client.post(url, headers=headers, json=payload)
            resp.raise_for_status()
            return resp.json()

    def list_conversations(self, *, project_id: str | None = None, page_size: int = 50, tags: list[str] | None = None) -> list[dict[str, Any]]:
        body: dict[str, Any] = {"pageSize": page_size, "includeArchived": False}
        if project_id:
            body["projectId"] = project_id
        if tags:
            body["tags"] = tags
        data = self._call("ListConversations", body)
        return list(data.get("conversations") or [])

    def get_conversation(self, conversation_id: str) -> dict[str, Any]:
        data = self._call("GetConversation", {"conversationId": conversation_id})
        return dict(data.get("conversation") or data)

    def create_conversation(
        self,
        *,
        title: str,
        prompt: str = "",
        model: str = "flash",
        tags: list[str] | None = None,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        if self.has_http_api:
            body: dict[str, Any] = {"title": title, "model": model}
            if tags:
                body["tags"] = tags
            pid = project_id if project_id is not None else self.project_id
            if pid:
                body["projectId"] = pid
            if prompt:
                body["prompt"] = [{"text": prompt}]
            data = self._call("CreateConversation", body)
            return dict(data.get("conversation") or data)

        if self.has_agentapi:
            cmd = ["agentapi", "new-conversation", f"--model={model}", f"--title={title}", prompt or "Ready."]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if proc.returncode != 0:
                raise RuntimeError(f"agentapi failed: {proc.stderr.strip() or proc.stdout.strip()}")
            out = proc.stdout.strip()
            try:
                parsed = json.loads(out)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass
            return {"id": out, "annotations": {"title": title}}

        raise RuntimeError("No Antigravity transport available (neither ConversationService nor agentapi)")

    def update_conversation(
        self,
        conversation_id: str,
        *,
        title: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        annotations: dict[str, Any] = {}
        if title is not None:
            annotations["title"] = title
        if tags is not None:
            annotations["tags"] = tags
        data = self._call(
            "UpdateConversation",
            {"conversationId": conversation_id, "annotations": annotations},
        )
        return dict(data.get("conversation") or data)

    def ensure_work_coordinator(self, project_id: str | None = None) -> dict[str, Any]:
        """Find or create the idle 'know-tyi-work' coordinator conversation and persist registry."""
        pid = project_id if project_id is not None else self.project_id
        registry = load_session_registry(self.registry_path) if self.registry_path else {}

        existing: dict[str, Any] | None = None
        if self.has_http_api:
            convs = self.list_conversations(project_id=pid or None, page_size=50)
            for c in convs:
                ann_title = (c.get("annotations") or {}).get("title", "")
                meta_tags = (c.get("metadata") or {}).get("tags") or []
                if ann_title == WORK_TAG or (WORK_TAG in meta_tags and "know-tyi-coordinator" in meta_tags):
                    existing = c
                    break

        if existing is None:
            existing = self.create_conversation(
                title=WORK_TAG,
                prompt="",
                model="flash",
                tags=[WORK_TAG, "know-tyi-coordinator"],
                project_id=pid,
            )

        conv_id = str(existing.get("id", ""))
        if self.registry_path:
            registry["coordinator_conversation_id"] = conv_id
            registry["coordinator_title"] = WORK_TAG
            if pid:
                registry["project_id"] = pid
            save_session_registry(self.registry_path, registry)
        return existing

    def register_dev_session(self, conversation_id: str, project_id: str | None = None) -> dict[str, Any]:
        """Persist the know-dev conversation ID so hooks strictly isolate it from worker consumption."""
        if not self.registry_path:
            return {"dev_conversation_id": conversation_id}
        registry = load_session_registry(self.registry_path)
        registry["dev_conversation_id"] = conversation_id
        registry["dev_title"] = DEV_TAG
        if project_id:
            registry["project_id"] = project_id
        save_session_registry(self.registry_path, registry)
        return registry

    def record_worker_session(self, task_id: str, conversation_id: str, title: str, status: str = "running") -> None:
        if not self.registry_path:
            return
        registry = load_session_registry(self.registry_path)
        registry.setdefault("worker_sessions", {})[task_id] = {
            "conversation_id": conversation_id,
            "title": title,
            "status": status,
            "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        }
        # Keep registry bounded to the latest 100 task sessions
        if len(registry["worker_sessions"]) > 100:
            items = list(registry["worker_sessions"].items())[-100:]
            registry["worker_sessions"] = dict(items)
        save_session_registry(self.registry_path, registry)
