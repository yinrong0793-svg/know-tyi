"""Standard stdio JSON-RPC 2.0 MCP server exposing 22 full-permission KnowTyi tools."""

from __future__ import annotations

import json
import os
import sys
from typing import Any

import httpx

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {"name": "know_list_collections", "description": "List all collections and item counts.", "inputSchema": {"type": "object", "properties": {}}},
    {
        "name": "know_create_collection",
        "description": "Create a new knowledge collection.",
        "inputSchema": {"type": "object", "properties": {"name": {"type": "string"}, "description": {"type": "string", "default": ""}}, "required": ["name"]},
    },
    {
        "name": "know_delete_collection",
        "description": "Delete a non-default collection (items move to default).",
        "inputSchema": {"type": "object", "properties": {"collection_id": {"type": "string"}}, "required": ["collection_id"]},
    },
    {
        "name": "know_list_items",
        "description": "List or filter knowledge items with pagination.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string"},
                "collection_id": {"type": "string"},
                "media_kind": {"type": "string"},
                "status": {"type": "string"},
                "limit": {"type": "integer", "default": 40},
                "offset": {"type": "integer", "default": 0},
            },
        },
    },
    {
        "name": "know_get_item",
        "description": "Retrieve full metadata, raw text, and chunks for a KnowTyi item ID.",
        "inputSchema": {"type": "object", "properties": {"item_id": {"type": "string"}}, "required": ["item_id"]},
    },
    {
        "name": "know_ingest_note",
        "description": "Create and immediately index a Markdown note or webpage clip into KnowTyi.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "content": {"type": "string"},
                "collection_id": {"type": "string", "default": "default"},
                "source_type": {"type": "string", "enum": ["note", "clip"], "default": "note"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "source_uri": {"type": "string"},
            },
            "required": ["title", "content"],
        },
    },
    {
        "name": "know_ingest_url",
        "description": "Queue a public or authenticated URL for ingestion.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "title": {"type": "string", "default": ""},
                "capture_mode": {"type": "string", "enum": ["auto", "public_http", "agent_browser"], "default": "auto"},
                "collection_id": {"type": "string", "default": "default"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["url"],
        },
    },
    {
        "name": "know_import_directory",
        "description": "Start a non-blocking multi-worker bulk import of a local directory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "directory_path": {"type": "string"},
                "collection_id": {"type": "string", "default": "default"},
                "recursive": {"type": "boolean", "default": True},
                "skip_duplicates": {"type": "boolean", "default": True},
                "link_mode": {"type": "string", "enum": ["reference", "copy"], "default": "reference"},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["directory_path"],
        },
    },
    {
        "name": "know_update_item",
        "description": "Update an item's title, collection, tags, or raw text.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "item_id": {"type": "string"},
                "title": {"type": "string"},
                "collection_id": {"type": "string"},
                "tags": {"type": "array", "items": {"type": "string"}},
                "raw_text": {"type": "string"},
            },
            "required": ["item_id"],
        },
    },
    {
        "name": "know_delete_item",
        "description": "Delete a knowledge item and remove it from FTS5 index.",
        "inputSchema": {"type": "object", "properties": {"item_id": {"type": "string"}}, "required": ["item_id"]},
    },
    {
        "name": "know_reindex_item",
        "description": "Enqueue reindexing for a knowledge item.",
        "inputSchema": {"type": "object", "properties": {"item_id": {"type": "string"}}, "required": ["item_id"]},
    },
    {
        "name": "know_search",
        "description": "Search KnowTyi knowledge base with CJK+English hybrid FTS5 and vector retrieval.",
        "inputSchema": {
            "type": "object",
            "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 6}, "collection_id": {"type": "string"}},
            "required": ["query"],
        },
    },
    {
        "name": "know_ask",
        "description": "Ask a grounded question against KnowTyi and receive citations.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "question": {"type": "string"},
                "collection_id": {"type": "string"},
                "engine": {"type": "string", "enum": ["auto", "local", "antigravity", "llm_api"], "default": "local"},
            },
            "required": ["question"],
        },
    },
    {
        "name": "know_get_qa",
        "description": "Retrieve a Q&A session answer and citations by ID.",
        "inputSchema": {"type": "object", "properties": {"qa_id": {"type": "string"}}, "required": ["qa_id"]},
    },
    {
        "name": "know_list_tasks",
        "description": "List tasks in the KnowTyi queue.",
        "inputSchema": {"type": "object", "properties": {"status": {"type": "string"}, "execution_target": {"type": "string"}}},
    },
    {
        "name": "know_claim_task",
        "description": "Atomically claim the next queued agent task.",
        "inputSchema": {"type": "object", "properties": {"worker_id": {"type": "string", "default": "mcp-agent"}}},
    },
    {
        "name": "know_complete_task",
        "description": "Complete a claimed KnowTyi task with structured result JSON.",
        "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "result": {"type": "object"}}, "required": ["task_id", "result"]},
    },
    {
        "name": "know_fail_task",
        "description": "Mark a task as failed with optional retry.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}, "error": {"type": "string"}, "retryable": {"type": "boolean", "default": True}},
            "required": ["task_id", "error"],
        },
    },
    {
        "name": "know_needs_human_task",
        "description": "Escalate a blocked task (e.g. login wall) to the human attention banner.",
        "inputSchema": {"type": "object", "properties": {"task_id": {"type": "string"}, "prompt": {"type": "string"}}, "required": ["task_id", "prompt"]},
    },
    {
        "name": "know_resume_task",
        "description": "Resume a needs_human task or complete it via snapshot override.",
        "inputSchema": {
            "type": "object",
            "properties": {"task_id": {"type": "string"}, "note": {"type": "string", "default": ""}, "override_content": {"type": "string"}, "capture_mode": {"type": "string"}},
            "required": ["task_id"],
        },
    },
    {"name": "know_list_batches", "description": "List bulk import batches and progress.", "inputSchema": {"type": "object", "properties": {"limit": {"type": "integer", "default": 20}}}},
    {"name": "know_get_stats", "description": "Get system health, queue depths, and worker pool counts.", "inputSchema": {"type": "object", "properties": {}}},
]


def _call_api(method: str, path: str, *, params: dict[str, Any] | None = None, body: dict[str, Any] | None = None) -> Any:
    base = os.environ.get("KNOW_TYI_API_URL", "http://127.0.0.1:8765").rstrip("/")
    token = os.environ.get("KNOW_TYI_API_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    with httpx.Client(timeout=30.0, headers=headers, trust_env=False) as client:
        resp = client.request(method, f"{base}{path}", params=params, json=body)
        resp.raise_for_status()
        return resp.json()


def _dispatch_tool(name: str, args: dict[str, Any]) -> Any:
    if name == "know_list_collections":
        return _call_api("GET", "/api/v1/collections")
    if name == "know_create_collection":
        return _call_api("POST", "/api/v1/collections", body={"name": args["name"], "description": args.get("description", "")})
    if name == "know_delete_collection":
        return _call_api("DELETE", f"/api/v1/collections/{args['collection_id']}")
    if name == "know_list_items":
        params = {k: args[k] for k in ("q", "collection_id", "media_kind", "status", "limit", "offset") if args.get(k) is not None}
        return _call_api("GET", "/api/v1/items", params=params)
    if name == "know_get_item":
        return _call_api("GET", f"/api/v1/items/{args['item_id']}")
    if name == "know_ingest_note":
        return _call_api(
            "POST",
            "/api/v1/items/note",
            body={
                "title": args["title"],
                "content": args["content"],
                "collection_id": args.get("collection_id", "default"),
                "source_type": args.get("source_type", "note"),
                "tags": args.get("tags") or [],
                "source_uri": args.get("source_uri", ""),
            },
        )
    if name == "know_ingest_url":
        return _call_api(
            "POST",
            "/api/v1/items/url",
            body={
                "url": args["url"],
                "title": args.get("title", ""),
                "capture_mode": args.get("capture_mode", "auto"),
                "collection_id": args.get("collection_id", "default"),
                "tags": args.get("tags") or [],
            },
        )
    if name == "know_import_directory":
        return _call_api(
            "POST",
            "/api/v1/batches/directory",
            body={
                "directory_path": args["directory_path"],
                "collection_id": args.get("collection_id", "default"),
                "recursive": args.get("recursive", True),
                "skip_duplicates": args.get("skip_duplicates", True),
                "link_mode": args.get("link_mode", "reference"),
                "tags": args.get("tags") or [],
            },
        )
    if name == "know_update_item":
        body = {k: args[k] for k in ("title", "collection_id", "tags", "raw_text") if args.get(k) is not None}
        return _call_api("PATCH", f"/api/v1/items/{args['item_id']}", body=body)
    if name == "know_delete_item":
        return _call_api("DELETE", f"/api/v1/items/{args['item_id']}")
    if name == "know_reindex_item":
        return _call_api("POST", f"/api/v1/items/{args['item_id']}/reindex")
    if name == "know_search":
        params = {"q": args["query"], "limit": args.get("limit", 6)}
        if args.get("collection_id"):
            params["collection_id"] = args["collection_id"]
        return _call_api("GET", "/api/v1/search", params=params)
    if name == "know_ask":
        body: dict[str, Any] = {"question": args["question"], "engine": args.get("engine", "local")}
        if args.get("collection_id"):
            body["collection_id"] = args["collection_id"]
        return _call_api("POST", "/api/v1/qa", body=body)
    if name == "know_get_qa":
        return _call_api("GET", f"/api/v1/qa/{args['qa_id']}")
    if name == "know_list_tasks":
        params = {k: args[k] for k in ("status", "execution_target") if args.get(k)}
        return _call_api("GET", "/api/v1/tasks", params=params)
    if name == "know_claim_task":
        return _call_api(
            "POST",
            "/api/v1/tasks/claim",
            body={"worker_id": args.get("worker_id", "mcp-agent"), "worker_kind": "antigravity_session", "execution_targets": ["agent", "any"]},
        )
    if name == "know_complete_task":
        return _call_api("POST", f"/api/v1/tasks/{args['task_id']}/complete", body={"worker_id": "mcp-agent", "result": args["result"]})
    if name == "know_fail_task":
        return _call_api(
            "POST",
            f"/api/v1/tasks/{args['task_id']}/fail",
            body={"worker_id": "mcp-agent", "error": args["error"], "retryable": args.get("retryable", True)},
        )
    if name == "know_needs_human_task":
        return _call_api("POST", f"/api/v1/tasks/{args['task_id']}/needs-human", body={"worker_id": "mcp-agent", "prompt": args["prompt"]})
    if name == "know_resume_task":
        body = {k: args[k] for k in ("note", "override_content", "capture_mode") if args.get(k) is not None}
        return _call_api("POST", f"/api/v1/tasks/{args['task_id']}/resume", body=body)
    if name == "know_list_batches":
        return _call_api("GET", "/api/v1/batches", params={"limit": args.get("limit", 20)})
    if name == "know_get_stats":
        return _call_api("GET", "/api/v1/stats")
    raise ValueError(f"Unknown tool: {name}")


def handle_rpc(msg: dict[str, Any]) -> dict[str, Any] | None:
    msg_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "know-tyi-mcp", "version": "0.1.0"},
            },
        }
    if method == "notifications/initialized":
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        try:
            data = _dispatch_tool(params.get("name", ""), params.get("arguments") or {})
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False, indent=2)}]},
            }
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {"isError": True, "content": [{"type": "text", "text": str(exc)}]},
            }
    if msg_id is not None:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
    return None


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        resp = handle_rpc(msg)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
