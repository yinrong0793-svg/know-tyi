"""Pydantic v2 schemas for KnowTyi REST API, task queue, and provenance citations."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

SourceType = Literal["file", "media", "url", "auth_url", "note", "clip"]
MediaKind = Literal["text", "document", "image", "audio", "video", "webpage"]
ItemStatus = Literal["pending", "processing", "ready", "needs_human", "error"]
CaptureMode = Literal["auto", "public_http", "agent_browser", "snapshot"]
TaskType = Literal["ingest_file", "ingest_url", "media_analyze", "qa", "reindex", "custom"]
TaskStatus = Literal[
    "queued",
    "leased",
    "running",
    "needs_human",
    "completed",
    "failed",
    "cancelled",
]
ExecutionTarget = Literal["local", "agent", "any"]
QaEngine = Literal["auto", "local", "antigravity", "llm_api"]
WorkerKind = Literal["local_pool", "antigravity_bridge", "antigravity_session", "webhook"]


class CollectionCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(default="", max_length=500)


class CollectionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)


class BulkItemIdsRequest(BaseModel):
    item_ids: list[str] = Field(..., min_length=1, max_length=2000)


class BulkItemMoveRequest(BaseModel):
    item_ids: list[str] = Field(..., min_length=1, max_length=2000)
    collection_id: str = Field(..., min_length=1)


class BatchDirectoryRequest(BaseModel):
    directory_path: str = Field(..., min_length=1, max_length=2000)
    collection_id: str = "default"
    extensions: list[str] | str | None = None
    recursive: bool = True
    skip_duplicates: bool = True
    link_mode: Literal["reference", "copy"] = "reference"
    tags: list[str] = Field(default_factory=list)
    max_file_mb: int = Field(default=200, ge=1, le=2048)


class BatchUrlsRequest(BaseModel):
    urls: list[str] = Field(..., min_length=1, max_length=5000)
    collection_id: str = "default"
    capture_mode: CaptureMode = "auto"
    tags: list[str] = Field(default_factory=list)


class BatchUploadInitRequest(BaseModel):
    title: str = Field(default="文件夹批量上传", max_length=200)
    collection_id: str = "default"
    expected_files: int = Field(default=0, ge=0)
    tags: list[str] = Field(default_factory=list)


class BatchUploadFinalizeRequest(BaseModel):
    total_count: int | None = Field(default=None, ge=0)


class CollectionOut(BaseModel):
    id: str
    name: str
    description: str
    item_count: int = 0
    created_at: str


class ChunkOut(BaseModel):
    id: str
    item_id: str
    chunk_index: int
    heading: str
    locator: str
    char_start: int
    char_end: int
    content: str
    created_at: str


class ItemOut(BaseModel):
    id: str
    collection_id: str
    title: str
    source_type: str
    media_kind: str
    mime_type: str
    source_uri: str
    blob_sha256: str
    byte_size: int
    capture_mode: str
    status: str
    summary: str
    tags: list[str]
    metadata: dict[str, Any]
    error_message: str
    chunk_count: int = 0
    has_thumb: bool = False
    has_blob: bool = False
    raw_url: str = ""
    thumb_url: str = ""
    created_at: str
    updated_at: str


class ItemDetailOut(ItemOut):
    raw_text: str = ""
    chunks: list[ChunkOut] = Field(default_factory=list)


class ItemPatch(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    collection_id: str | None = None
    tags: list[str] | None = None
    raw_text: str | None = None
    summary: str | None = None
    reindex: bool = False


class NoteCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=300)
    content: str = Field(..., min_length=1)
    collection_id: str = "default"
    source_type: Literal["note", "clip"] = "note"
    source_uri: str = ""
    tags: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class UrlIngestRequest(BaseModel):
    url: str = Field(..., min_length=8, max_length=4000)
    title: str = Field(default="", max_length=300)
    collection_id: str = "default"
    capture_mode: CaptureMode = "auto"
    tags: list[str] = Field(default_factory=list)
    custom_headers: dict[str, str] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=2000)


class Citation(BaseModel):
    index: int
    item_id: str
    chunk_id: str
    item_title: str
    source_type: str
    source_uri: str
    locator: str
    verbatim_excerpt: str
    score: float


class SearchHit(BaseModel):
    chunk_id: str
    item_id: str
    item_title: str
    collection_id: str
    source_type: str
    media_kind: str
    source_uri: str
    heading: str
    locator: str
    verbatim_excerpt: str
    score: float
    fts_rank: int | None = None
    vec_rank: int | None = None
    match_reason: str = "hybrid"


class SearchResponse(BaseModel):
    query: str
    total: int
    hits: list[SearchHit]


class QaCreateRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)
    collection_id: str | None = None
    engine: QaEngine = "auto"
    top_k: int = Field(default=6, ge=1, le=20)
    item_ids: list[str] | None = None


class QaSessionOut(BaseModel):
    id: str
    question: str
    collection_id: str | None
    engine: str
    status: str
    answer_markdown: str
    citations: list[Citation]
    task_id: str | None
    worker_info: dict[str, Any]
    created_at: str
    completed_at: str | None


class TaskCreateRequest(BaseModel):
    task_type: TaskType = "custom"
    execution_target: ExecutionTarget = "agent"
    priority: int = Field(default=5, ge=1, le=10)
    item_id: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class TaskClaimRequest(BaseModel):
    worker_id: str = Field(..., min_length=1, max_length=120)
    worker_kind: WorkerKind = "antigravity_session"
    execution_targets: list[ExecutionTarget] = Field(default_factory=lambda: ["agent", "any"])
    task_types: list[TaskType] | None = None
    lease_seconds: int = Field(default=180, ge=30, le=3600)
    session_id: str = ""
    session_title: str = ""


class TaskHeartbeatRequest(BaseModel):
    worker_id: str = ""
    message: str = ""
    session_id: str = ""
    session_title: str = ""
    lease_seconds: int = Field(default=180, ge=30, le=3600)


class TaskCompleteRequest(BaseModel):
    worker_id: str = ""
    result: dict[str, Any] = Field(default_factory=dict)


class TaskFailRequest(BaseModel):
    worker_id: str = ""
    error: str = Field(..., min_length=1, max_length=4000)
    retryable: bool = True


class TaskNeedsHumanRequest(BaseModel):
    worker_id: str = ""
    prompt: str = Field(..., min_length=1, max_length=2000)
    metadata: dict[str, Any] = Field(default_factory=dict)


class TaskResumeRequest(BaseModel):
    note: str = Field(default="", max_length=2000)
    override_content: str | None = None
    override_title: str | None = None
    capture_mode: CaptureMode | None = None


class TaskEventOut(BaseModel):
    id: int
    task_id: str
    event_type: str
    message: str
    payload: dict[str, Any]
    created_at: str


class TaskOut(BaseModel):
    id: str
    task_type: str
    status: str
    priority: int
    execution_target: str
    batch_id: str | None = None
    item_id: str | None
    qa_id: str | None
    payload: dict[str, Any]
    result: dict[str, Any]
    human_prompt: str
    error_message: str
    assigned_worker: str
    worker_kind: str
    session_id: str
    session_title: str
    attempts: int
    max_attempts: int
    lease_expires_at: str | None
    heartbeat_at: str | None
    created_at: str
    started_at: str | None
    completed_at: str | None
    events: list[TaskEventOut] = Field(default_factory=list)


class WorkerRegisterRequest(BaseModel):
    worker_id: str = Field(..., min_length=1, max_length=120)
    worker_name: str = Field(..., min_length=1, max_length=200)
    worker_kind: WorkerKind
    role: str = Field(default="worker", max_length=60)
    pid: int | None = None
    capabilities: list[str] = Field(default_factory=list)
    max_concurrency: int = Field(default=1, ge=1, le=64)
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkerHeartbeatRequest(BaseModel):
    status: str = "online"
    current_task_id: str | None = None
    metadata: dict[str, Any] | None = None


class WorkerOut(BaseModel):
    worker_id: str
    worker_name: str
    worker_kind: str
    role: str
    pid: int | None
    capabilities: list[str]
    status: str
    current_task_id: str | None
    max_concurrency: int
    metadata: dict[str, Any]
    last_heartbeat: str
    created_at: str
    is_alive: bool = True
