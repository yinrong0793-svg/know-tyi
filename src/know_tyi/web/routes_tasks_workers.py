"""REST/SSE routes for task queue, workers, health, stats, and Antigravity integration status."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse

from know_tyi.config import Settings
from know_tyi.db import Database
from know_tyi.integrations.antigravity.client import DEV_TAG, WORK_TAG, load_session_registry
from know_tyi.models import (
    TaskClaimRequest,
    TaskCompleteRequest,
    TaskCreateRequest,
    TaskFailRequest,
    TaskHeartbeatRequest,
    TaskNeedsHumanRequest,
    TaskResumeRequest,
    WorkerHeartbeatRequest,
    WorkerRegisterRequest,
)
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.web.deps import (
    get_app_settings,
    get_db,
    get_event_bus,
    get_task_manager,
    require_api_token,
)

router = APIRouter(prefix="/api/v1", tags=["tasks-workers"])


@router.get("/health")
def health(db: Database = Depends(get_db), settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    stats = db.get_stats()
    return {
        "status": "ok",
        "service": "know-tyi",
        "version": "0.1.0",
        "api_auth_enabled": bool(settings.api_token.strip()),
        "stats": stats,
    }


@router.get("/stats")
def stats(db: Database = Depends(get_db)) -> dict[str, Any]:
    return db.get_stats()


@router.get("/tasks")
def list_tasks(
    status: str | None = Query(default=None),
    execution_target: str | None = Query(default=None),
    task_type: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=200),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    tasks = db.list_tasks(
        status=status or None,
        execution_target=execution_target or None,
        task_type=task_type or None,
        limit=limit,
    )
    return {"tasks": tasks, "count": len(tasks)}


@router.get("/tasks/{task_id}")
def get_task(task_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    task = db.get_task(task_id, include_events=True)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks", dependencies=[Depends(require_api_token)])
def create_task(payload: TaskCreateRequest, tasks: TaskManager = Depends(get_task_manager)) -> dict[str, Any]:
    task = tasks.enqueue(
        task_type=payload.task_type,
        execution_target=payload.execution_target,
        priority=payload.priority,
        item_id=payload.item_id,
        payload=payload.payload,
    )
    return {"task": task}


@router.post("/tasks/claim", dependencies=[Depends(require_api_token)])
def claim_task(payload: TaskClaimRequest, tasks: TaskManager = Depends(get_task_manager)) -> dict[str, Any]:
    task = tasks.claim(
        worker_id=payload.worker_id,
        worker_kind=payload.worker_kind,
        execution_targets=list(payload.execution_targets),
        task_types=list(payload.task_types) if payload.task_types else None,
        lease_seconds=payload.lease_seconds,
        session_id=payload.session_id,
        session_title=payload.session_title,
    )
    return {"task": task}


@router.post("/tasks/{task_id}/heartbeat", dependencies=[Depends(require_api_token)])
def heartbeat_task(
    task_id: str,
    payload: TaskHeartbeatRequest,
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    task = tasks.heartbeat(
        task_id,
        worker_id=payload.worker_id,
        message=payload.message,
        session_id=payload.session_id,
        session_title=payload.session_title,
        lease_seconds=payload.lease_seconds,
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/complete", dependencies=[Depends(require_api_token)])
def complete_task(
    task_id: str,
    payload: TaskCompleteRequest,
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    task = tasks.complete(task_id, payload.result, worker_id=payload.worker_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/fail", dependencies=[Depends(require_api_token)])
def fail_task(
    task_id: str,
    payload: TaskFailRequest,
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    task = tasks.fail(task_id, payload.error, worker_id=payload.worker_id, retryable=payload.retryable)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/needs-human", dependencies=[Depends(require_api_token)])
def needs_human_task(
    task_id: str,
    payload: TaskNeedsHumanRequest,
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    task = tasks.mark_needs_human(task_id, payload.prompt, worker_id=payload.worker_id, metadata=payload.metadata)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/resume", dependencies=[Depends(require_api_token)])
def resume_task(
    task_id: str,
    payload: TaskResumeRequest,
    tasks: TaskManager = Depends(get_task_manager),
) -> dict[str, Any]:
    task = tasks.resume_from_human(
        task_id,
        note=payload.note,
        override_content=payload.override_content,
        override_title=payload.override_title,
        capture_mode=payload.capture_mode,
    )
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/retry", dependencies=[Depends(require_api_token)])
def retry_task(task_id: str, tasks: TaskManager = Depends(get_task_manager)) -> dict[str, Any]:
    task = tasks.retry(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.post("/tasks/{task_id}/cancel", dependencies=[Depends(require_api_token)])
def cancel_task(task_id: str, tasks: TaskManager = Depends(get_task_manager)) -> dict[str, Any]:
    task = tasks.cancel(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    return {"task": task}


@router.get("/workers")
def list_workers(db: Database = Depends(get_db)) -> dict[str, Any]:
    return {"workers": db.list_workers()}


@router.post("/workers/register", dependencies=[Depends(require_api_token)])
def register_worker(
    payload: WorkerRegisterRequest,
    db: Database = Depends(get_db),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    worker = db.upsert_worker(
        worker_id=payload.worker_id,
        worker_name=payload.worker_name,
        worker_kind=payload.worker_kind,
        role=payload.role,
        pid=payload.pid,
        capabilities=payload.capabilities,
        max_concurrency=payload.max_concurrency,
        metadata=payload.metadata,
    )
    events.publish("worker.updated", worker)
    return {"worker": worker}


@router.post("/workers/{worker_id}/heartbeat", dependencies=[Depends(require_api_token)])
def heartbeat_worker(
    worker_id: str,
    payload: WorkerHeartbeatRequest,
    db: Database = Depends(get_db),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    worker = db.heartbeat_worker(
        worker_id,
        status=payload.status,
        current_task_id=payload.current_task_id,
        metadata=payload.metadata,
    )
    if not worker:
        raise HTTPException(status_code=404, detail="Worker not found")
    events.publish("worker.updated", worker)
    return {"worker": worker}


@router.get("/events/stream")
async def stream_events(events: EventBus = Depends(get_event_bus)) -> StreamingResponse:
    return StreamingResponse(
        events.subscribe(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/integrations/antigravity/status")
def antigravity_status(db: Database = Depends(get_db), settings: Settings = Depends(get_app_settings)) -> dict[str, Any]:
    reg = load_session_registry(settings.sessions_registry_path)
    workers = db.list_workers()
    bridge = next((w for w in workers if w["worker_kind"] == "antigravity_bridge"), None)
    base_url = settings.public_base_url
    bookmarklet = (
        "javascript:(()=>{const t=document.title;const u=location.href;"
        "const s=window.getSelection().toString().trim();"
        "const c=s||(document.body?document.body.innerText.slice(0,12000):'');"
        f"fetch('{base_url}/api/v1/items/note',"
        "{method:'POST',headers:{'Content-Type':'application/json'},"
        "body:JSON.stringify({title:t,content:c,source_type:'clip',source_uri:u,tags:['bookmarklet']})})"
        ".then(()=>alert('KnowTyi 已剪藏：'+t)).catch(e=>alert('剪藏失败：'+e));})();"
    )
    return {
        "work_role": WORK_TAG,
        "dev_role": DEV_TAG,
        "coordinator_conversation_id": reg.get("coordinator_conversation_id", ""),
        "dev_conversation_id": reg.get("dev_conversation_id", ""),
        "dev_isolation_enforced": True,
        "worker_sessions": reg.get("worker_sessions", {}),
        "bridge_online": bool(bridge and bridge["is_alive"]),
        "bridge": bridge,
        "max_agent_sessions": settings.max_agent_sessions,
        "bookmarklet": bookmarklet,
        "api_base_url": base_url,
    }
