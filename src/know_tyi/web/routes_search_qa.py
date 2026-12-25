"""REST routes for CJK+English hybrid search and task-queue grounded Q&A."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query

from know_tyi.db import Database
from know_tyi.models import QaCreateRequest
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.search import hybrid_search
from know_tyi.web.deps import get_db, get_event_bus, get_task_manager, require_api_token

router = APIRouter(prefix="/api/v1", tags=["search-qa"])


def _bridge_is_online(db: Database) -> bool:
    return any(w["worker_kind"] == "antigravity_bridge" and w["is_alive"] for w in db.list_workers())


@router.get("/search")
def search(
    q: str = Query(..., min_length=1),
    collection_id: str | None = Query(default=None),
    source_type: str | None = Query(default=None),
    media_kind: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=10, ge=1, le=50),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    hits = hybrid_search(
        db,
        q,
        collection_id=collection_id or None,
        source_type=source_type or None,
        media_kind=media_kind or None,
        status=status or None,
        limit=limit,
    )
    # Remove oversized raw 'content' duplicate; keep verbatim_excerpt
    trimmed = [
        {k: v for k, v in h.items() if k != "content"}
        for h in hits
    ]
    return {"query": q, "total": len(trimmed), "hits": trimmed}


@router.post("/qa", dependencies=[Depends(require_api_token)])
def create_qa(
    payload: QaCreateRequest,
    db: Database = Depends(get_db),
    tasks: TaskManager = Depends(get_task_manager),
    events: EventBus = Depends(get_event_bus),
) -> dict[str, Any]:
    bridge_online = _bridge_is_online(db)
    engine = payload.engine
    exec_target = "agent" if engine == "antigravity" else "local"

    hits = hybrid_search(
        db,
        payload.question,
        collection_id=payload.collection_id or None,
        item_ids=payload.item_ids or None,
        limit=payload.top_k,
    )
    candidate_hits = [
        {k: v for k, v in h.items() if k != "content"}
        for h in hits
    ]

    qa = db.create_qa_session(
        question=payload.question,
        collection_id=payload.collection_id or None,
        engine=engine,
    )
    task = tasks.enqueue(
        task_type="qa",
        execution_target=exec_target,
        priority=2,
        qa_id=qa["id"],
        payload={
            "question": payload.question,
            "collection_id": payload.collection_id,
            "engine": engine,
            "top_k": payload.top_k,
            "item_ids": payload.item_ids,
            "candidate_hits": candidate_hits,
        },
    )
    qa = db.update_qa_session(qa["id"], task_id=task["id"]) or qa
    events.publish("qa.updated", qa)
    return {"qa": qa, "task": task, "bridge_online": bridge_online}


@router.get("/qa")
def list_qa(
    limit: int = Query(default=40, ge=1, le=100),
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    return {"sessions": db.list_qa_sessions(limit=limit)}


@router.get("/qa/{qa_id}")
def get_qa(qa_id: str, db: Database = Depends(get_db)) -> dict[str, Any]:
    qa = db.get_qa_session(qa_id)
    if not qa:
        raise HTTPException(status_code=404, detail="QA session not found")
    return {"qa": qa}
