"""Strict know-tyi-work isolated Antigravity lifecycle hooks with protojson outputs."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from know_tyi.integrations.antigravity.client import WORK_TAG, load_session_registry

MAX_STOP_CONTINUATIONS = 5


def _default_registry_path(payload: dict[str, Any]) -> Path:
    data_dir = os.environ.get("KNOW_TYI_DATA_DIR", "").strip()
    if data_dir:
        return Path(data_dir) / "runtime" / "antigravity_sessions.json"
    workspaces = payload.get("workspacePaths") or []
    if workspaces:
        return Path(workspaces[0]) / "data" / "runtime" / "antigravity_sessions.json"
    return Path.cwd() / "data" / "runtime" / "antigravity_sessions.json"


def _api_base_url() -> str:
    return os.environ.get("KNOW_TYI_API_URL", "http://127.0.0.1:8765").rstrip("/")


def is_worker_conversation(payload: dict[str, Any], registry_path: Path | None = None) -> bool:
    """Return True ONLY for know-tyi-work coordinator or spawned worker sub-sessions."""
    if os.environ.get("KNOW_TYI_WORKER_ROLE", "").strip().lower() == "work":
        return True
    conv_id = str(payload.get("conversationId") or "").strip()
    if not conv_id:
        return False
    reg_path = registry_path or _default_registry_path(payload)
    reg = load_session_registry(reg_path)
    # Explicitly reject know-dev conversation immediately.
    if reg.get("dev_conversation_id") and conv_id == reg["dev_conversation_id"]:
        return False
    if reg.get("coordinator_conversation_id") and conv_id == reg["coordinator_conversation_id"]:
        return True
    worker_sessions = reg.get("worker_sessions") or {}
    for entry in worker_sessions.values():
        if isinstance(entry, dict) and entry.get("conversation_id") == conv_id:
            return True

    # Optional fallback lookup against local ConversationService only if configured
    ls_addr = os.environ.get("ANTIGRAVITY_LS_ADDRESS", "").strip()
    csrf = os.environ.get("ANTIGRAVITY_CSRF_TOKEN", "").strip()
    if ls_addr and csrf:
        try:
            with httpx.Client(timeout=2.0, trust_env=False) as client:
                resp = client.post(
                    f"http://{ls_addr}/product.v1.ConversationService/GetConversation",
                    headers={
                        "Content-Type": "application/json",
                        "Connect-Protocol-Version": "1",
                        "x-antigravity-csrf-token": csrf,
                    },
                    json={"conversationId": conv_id},
                )
                if resp.status_code == 200:
                    conv = resp.json().get("conversation") or resp.json()
                    title = str((conv.get("annotations") or {}).get("title") or "")
                    tags = [str(t) for t in ((conv.get("metadata") or {}).get("tags") or [])]
                    if WORK_TAG in title or WORK_TAG in tags:
                        return True
        except Exception:
            pass
    return False


def _load_hook_state(payload: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    art_dir = str(payload.get("artifactDirectoryPath") or "").strip()
    base = Path(art_dir) / "scratch" if art_dir else _default_registry_path(payload).parent
    base.mkdir(parents=True, exist_ok=True)
    path = base / ".know_tyi_hook_state.json"
    if path.exists():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return path, data
        except Exception:
            pass
    return path, {}


def _save_hook_state(path: Path, state: dict[str, Any]) -> None:
    try:
        path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _fetch_queued_agent_tasks(api_url: str, limit: int = 3) -> list[dict[str, Any]]:
    token = os.environ.get("KNOW_TYI_API_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with httpx.Client(timeout=2.5, headers=headers, trust_env=False) as client:
            resp = client.get(
                f"{api_url}/api/v1/tasks",
                params={"status": "queued", "execution_target": "agent", "limit": limit},
            )
            if resp.status_code == 200:
                data = resp.json()
                return list(data if isinstance(data, list) else data.get("tasks") or [])
    except Exception:
        return []
    return []


def handle_hook_event(
    event_name: str,
    payload: dict[str, Any],
    *,
    registry_path: Path | None = None,
    api_url: str | None = None,
) -> dict[str, Any]:
    """Process a single Antigravity hook event and return strict camelCase protojson."""
    if not is_worker_conversation(payload, registry_path=registry_path):
        return {}

    target_api = (api_url or _api_base_url()).rstrip("/")
    conv_id = str(payload.get("conversationId") or "unknown")

    if event_name == "SessionStart":
        queued = _fetch_queued_agent_tasks(target_api, limit=5)
        msg = f"KnowTyi worker hook active ({WORK_TAG}). API: {target_api}. Pending agent tasks: {len(queued)}."
        return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}

    if event_name == "PreInvocation":
        # Debounce to turn start only (invocationNum == 0)
        if int(payload.get("invocationNum", 0)) != 0:
            return {}
        queued = _fetch_queued_agent_tasks(target_api, limit=3)
        if not queued:
            return {}
        state_path, state = _load_hook_state(payload)
        first_id = queued[0].get("id", "")
        key = f"pre_{conv_id}"
        if state.get(key) == first_id:
            return {}
        state[key] = first_id
        _save_hook_state(state_path, state)
        msg = (
            f"KnowTyi queue has {len(queued)} pending agent task(s), next: {first_id} "
            f"({queued[0].get('task_type', 'custom')}). Inspect via {target_api}/api/v1/tasks/{first_id}."
        )
        return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}], "terminationBehavior": ""}

    if event_name == "PostToolUse":
        return {}

    if event_name == "Stop":
        reason_code = str(payload.get("terminationReason") or "")
        if reason_code != "NO_TOOL_CALL":
            return {"decision": "stop"}
        if payload.get("continuationActive"):
            return {"decision": "stop"}
        state_path, state = _load_hook_state(payload)
        count_key = f"stop_count_{conv_id}"
        count = int(state.get(count_key, 0))
        if count >= MAX_STOP_CONTINUATIONS:
            return {"decision": "stop"}
        queued = _fetch_queued_agent_tasks(target_api, limit=1)
        if not queued:
            if count_key in state:
                state.pop(count_key, None)
                _save_hook_state(state_path, state)
            return {"decision": "stop"}
        nxt = queued[0]
        state[count_key] = count + 1
        _save_hook_state(state_path, state)
        return {
            "decision": "continue",
            "reason": (
                f"KnowTyi queue has pending agent task {nxt.get('id')} ({nxt.get('task_type')}). "
                f"Fetch details from {target_api}/api/v1/tasks/{nxt.get('id')}, execute it, and POST /complete."
            ),
        }

    return {}


def main() -> None:
    event_name = sys.argv[1] if len(sys.argv) > 1 else ""
    raw = sys.stdin.read().strip()
    try:
        payload = json.loads(raw) if raw else {}
    except Exception:
        payload = {}
    result = handle_hook_event(event_name, payload)
    sys.stdout.write(json.dumps(result, ensure_ascii=False))
    sys.stdout.flush()


if __name__ == "__main__":
    main()
