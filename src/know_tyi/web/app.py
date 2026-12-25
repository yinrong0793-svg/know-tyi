"""FastAPI application factory mounting API routers, local worker pool, and Calm Clarity Web UI."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from know_tyi import __version__
from know_tyi.config import Settings, get_settings
from know_tyi.db import Database
from know_tyi.ingest.bulk import BulkImportService
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.web import (
    routes_batches_admin,
    routes_items,
    routes_search_qa,
    routes_tasks_workers,
)
from know_tyi.workers.local_pool import LocalWorkerPool

STATIC_DIR = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None, *, start_local_pool: bool = True) -> FastAPI:
    cfg = settings or get_settings()
    cfg.ensure_dirs()
    db = Database(cfg.resolved_db_path)
    event_bus = EventBus()
    task_manager = TaskManager(db, event_bus, default_lease_seconds=cfg.lease_seconds)
    bulk_service = BulkImportService(db=db, task_manager=task_manager, event_bus=event_bus, settings=cfg)
    local_pool = LocalWorkerPool(
        db=db,
        task_manager=task_manager,
        event_bus=event_bus,
        settings=cfg,
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if start_local_pool:
            await local_pool.start()
        try:
            yield
        finally:
            if start_local_pool:
                await local_pool.stop()

    app = FastAPI(
        title="KnowTyi",
        version=__version__,
        description="Lightweight agent-native multimodal knowledge base with task-queue Q&A.",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = db
    app.state.event_bus = event_bus
    app.state.task_manager = task_manager
    app.state.bulk_service = bulk_service
    app.state.local_pool = local_pool

    app.include_router(routes_items.router)
    app.include_router(routes_search_qa.router)
    app.include_router(routes_tasks_workers.router)
    app.include_router(routes_batches_admin.router)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", include_in_schema=False)
    def serve_index() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app
