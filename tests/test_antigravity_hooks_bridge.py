"""Tests for strict know-dev hook isolation, protojson validity, and multi-subsession bridge."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import httpx

from know_tyi.integrations.antigravity.bridge import AntigravityBridge
from know_tyi.integrations.antigravity.client import save_session_registry
from know_tyi.integrations.antigravity.hooks import MAX_STOP_CONTINUATIONS, handle_hook_event


def _make_registry(tmp_path: Path) -> Path:
    reg = tmp_path / "antigravity_sessions.json"
    save_session_registry(
        reg,
        {
            "coordinator_conversation_id": "conv-work-001",
            "coordinator_title": "know-tyi-work",
            "dev_conversation_id": "conv-dev-999",
            "dev_title": "know-dev",
            "worker_sessions": {"tsk_abc": {"conversation_id": "conv-sub-002", "title": "know-tyi-work [qa:abc]"}},
        },
    )
    return reg


def test_know_dev_and_unknown_conversations_are_strictly_isolated(tmp_path: Path):
    reg = _make_registry(tmp_path)
    for event in ("SessionStart", "PreInvocation", "PostToolUse", "Stop"):
        out_dev = handle_hook_event(
            event,
            {"conversationId": "conv-dev-999", "invocationNum": 0, "terminationReason": "NO_TOOL_CALL"},
            registry_path=reg,
        )
        assert out_dev == {}

        out_other = handle_hook_event(
            event,
            {"conversationId": "conv-random-123", "invocationNum": 0, "terminationReason": "NO_TOOL_CALL"},
            registry_path=reg,
        )
        assert out_other == {}


def test_work_hooks_emit_strict_protojson_and_debounce(tmp_path: Path):
    reg = _make_registry(tmp_path)
    art = tmp_path / "art"
    fake_tasks = [{"id": "tsk_001", "task_type": "qa"}]

    with patch("know_tyi.integrations.antigravity.hooks._fetch_queued_agent_tasks", return_value=fake_tasks):
        start = handle_hook_event("SessionStart", {"conversationId": "conv-work-001"}, registry_path=reg)
        assert "injectSteps" in start
        assert isinstance(start["injectSteps"][0]["systemMessage"]["systemMessage"], str)

        # First PreInvocation on invocationNum == 0 injects once
        pre0 = handle_hook_event(
            "PreInvocation",
            {"conversationId": "conv-work-001", "invocationNum": 0, "artifactDirectoryPath": str(art)},
            registry_path=reg,
        )
        assert "injectSteps" in pre0

        # Repeated PreInvocation on same task is debounced
        pre0_dup = handle_hook_event(
            "PreInvocation",
            {"conversationId": "conv-work-001", "invocationNum": 0, "artifactDirectoryPath": str(art)},
            registry_path=reg,
        )
        assert pre0_dup == {}

        # invocationNum > 0 is skipped
        pre1 = handle_hook_event(
            "PreInvocation",
            {"conversationId": "conv-work-001", "invocationNum": 1, "artifactDirectoryPath": str(art)},
            registry_path=reg,
        )
        assert pre1 == {}

        # Stop hook continues while queued, stops on continuationActive=True, caps at MAX_STOP_CONTINUATIONS
        stop_cont = handle_hook_event(
            "Stop",
            {
                "conversationId": "conv-sub-002",
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": False,
                "artifactDirectoryPath": str(art),
            },
            registry_path=reg,
        )
        assert stop_cont["decision"] == "continue"

        stop_guard = handle_hook_event(
            "Stop",
            {
                "conversationId": "conv-sub-002",
                "terminationReason": "NO_TOOL_CALL",
                "continuationActive": True,
                "artifactDirectoryPath": str(art),
            },
            registry_path=reg,
        )
        assert stop_guard["decision"] == "stop"

        for _ in range(MAX_STOP_CONTINUATIONS + 2):
            last = handle_hook_event(
                "Stop",
                {
                    "conversationId": "conv-sub-002",
                    "terminationReason": "NO_TOOL_CALL",
                    "continuationActive": False,
                    "artifactDirectoryPath": str(art),
                },
                registry_path=reg,
            )
        assert last["decision"] == "stop"


class _FakeAgyClient:
    is_configured = True
    has_http_api = False

    def __init__(self):
        self.created: list[dict] = []

    def create_conversation(self, *, title: str, prompt: str, model: str, tags: list[str]):
        cid = f"sub_{len(self.created) + 1}"
        self.created.append({"id": cid, "title": title, "model": model, "tags": tags, "prompt": prompt})
        return {"id": cid}

    def record_worker_session(self, task_id: str, conversation_id: str, title: str, status: str = "running"):
        pass


async def test_bridge_respects_max_concurrent_sessions():
    queued = [
        {"id": "tsk_1", "task_type": "qa", "payload": {"question": "Q1"}},
        {"id": "tsk_2", "task_type": "qa", "payload": {"question": "Q2"}},
        {"id": "tsk_3", "task_type": "qa", "payload": {"question": "Q3"}},
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/tasks/claim":
            if queued:
                return httpx.Response(200, json={"task": queued.pop(0)})
            return httpx.Response(200, json={"task": None})
        if request.url.path.endswith("/heartbeat"):
            return httpx.Response(200, json={"task": {}})
        return httpx.Response(200, json={"status": "running"})

    fake_client = _FakeAgyClient()
    bridge = AntigravityBridge(
        api_url="http://127.0.0.1:8765",
        client=fake_client,  # type: ignore[arg-type]
        max_concurrent_sessions=2,
    )
    transport = httpx.MockTransport(handler)
    bridge._http = lambda timeout=15.0: httpx.AsyncClient(transport=transport, timeout=timeout)  # type: ignore[method-assign]

    dispatched = await bridge.dispatch_once()
    assert dispatched == 2
    assert len(bridge.active) == 2
    assert len(queued) == 1
    assert json.dumps(fake_client.created[0])


async def test_bridge_reconciles_completed_task_envelope():
    from know_tyi.integrations.antigravity.bridge import ActiveSession

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/tasks/tsk_done":
            return httpx.Response(200, json={"task": {"id": "tsk_done", "status": "completed"}})
        if request.url.path == "/api/v1/tasks/tsk_run":
            return httpx.Response(200, json={"task": {"id": "tsk_run", "status": "running"}})
        return httpx.Response(200, json={"task": None})

    fake_client = _FakeAgyClient()
    bridge = AntigravityBridge(
        api_url="http://127.0.0.1:8765",
        client=fake_client,  # type: ignore[arg-type]
        max_concurrent_sessions=1,
    )
    bridge.active["tsk_done"] = ActiveSession("tsk_done", "qa", "conv_done", "know-tyi-work [qa:done]")
    bridge.active["tsk_run"] = ActiveSession("tsk_run", "qa", "conv_run", "know-tyi-work [qa:run]")
    transport = httpx.MockTransport(handler)
    bridge._http = lambda timeout=15.0: httpx.AsyncClient(transport=transport, timeout=timeout)  # type: ignore[method-assign]

    await bridge._reconcile_active()
    assert "tsk_done" not in bridge.active
    assert "tsk_run" in bridge.active


def test_mcp_server_initialize_and_tools_list():
    from know_tyi.integrations.antigravity.mcp_server import handle_rpc

    init_resp = handle_rpc({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
    assert init_resp is not None
    assert init_resp["result"]["serverInfo"]["name"] == "know-tyi-mcp"

    list_resp = handle_rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
    assert list_resp is not None
    tools = list_resp["result"]["tools"]
    assert len(tools) == 22
    tool_names = {t["name"] for t in tools}
    for required in (
        "know_list_collections",
        "know_create_collection",
        "know_delete_collection",
        "know_import_directory",
        "know_ingest_url",
        "know_search",
        "know_ask",
        "know_claim_task",
        "know_complete_task",
        "know_fail_task",
        "know_needs_human_task",
        "know_resume_task",
        "know_list_batches",
        "know_get_stats",
    ):
        assert required in tool_names
