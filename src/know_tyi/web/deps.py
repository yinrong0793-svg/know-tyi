"""Shared FastAPI dependencies for auth and runtime state access."""

from __future__ import annotations

import secrets
from typing import Annotated

from fastapi import Header, HTTPException, Query, Request

from know_tyi.config import Settings
from know_tyi.db import Database
from know_tyi.ingest.bulk import BulkImportService
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager


def get_db(request: Request) -> Database:
    return request.app.state.db


def get_task_manager(request: Request) -> TaskManager:
    return request.app.state.task_manager


def get_event_bus(request: Request) -> EventBus:
    return request.app.state.event_bus


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


def get_bulk_service(request: Request) -> BulkImportService:
    return request.app.state.bulk_service


def require_api_token(
    request: Request,
    authorization: Annotated[str | None, Header()] = None,
    x_api_key: Annotated[str | None, Header()] = None,
    token: Annotated[str | None, Query()] = None,
) -> None:
    """Enforce optional KNOW_TYI_API_TOKEN (Bearer, X-API-Key, or ?token=) when configured."""
    settings: Settings = request.app.state.settings
    expected = settings.api_token.strip()
    if not expected:
        return
    provided = ""
    if authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    elif x_api_key:
        provided = x_api_key.strip()
    elif token:
        provided = token.strip()
    if not provided or not secrets.compare_digest(provided, expected):
        raise HTTPException(status_code=401, detail="Invalid or missing API token")
