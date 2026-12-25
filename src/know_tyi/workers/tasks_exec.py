"""Top-level picklable worker functions executed inside ProcessPoolExecutor child processes."""

from __future__ import annotations

import os
from typing import Any

from know_tyi.ingest.files import extract_file_payload
from know_tyi.ingest.urls import fetch_url_payload


def run_file_extract_job(
    file_path: str,
    filename: str,
    mime_type: str = "",
    thumbs_dir: str = "",
    sha256: str = "",
) -> dict[str, Any]:
    """Extract document/media metadata in a child OS process and report worker PID."""
    result = extract_file_payload(
        file_path=file_path,
        filename=filename,
        mime_type=mime_type,
        thumbs_dir=thumbs_dir,
        sha256=sha256,
    )
    result["worker_pid"] = os.getpid()
    return result


def run_url_fetch_job(
    url: str,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> dict[str, Any]:
    """Fetch a public URL and detect login walls inside a child OS process."""
    result = fetch_url_payload(url=url, headers=headers, timeout=timeout)
    result["worker_pid"] = os.getpid()
    return result
