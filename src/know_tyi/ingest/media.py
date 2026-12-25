"""Media classification, content-addressed blob storage, thumbnails, and HTTP Range parsing."""

from __future__ import annotations

import hashlib
import mimetypes
from pathlib import Path

from PIL import Image

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff", ".tif", ".svg"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".opus", ".flac", ".wma"}
VIDEO_EXTS = {".mp4", ".webm", ".mov", ".mkv", ".avi", ".m4v"}
DOC_EXTS = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".odt", ".odp", ".ods", ".rtf"}
TEXT_EXTS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".toml",
    ".xml",
    ".ini",
    ".cfg",
    ".log",
    ".py",
    ".js",
    ".ts",
    ".tsx",
    ".jsx",
    ".go",
    ".rs",
    ".java",
    ".c",
    ".cpp",
    ".h",
    ".sh",
    ".ps1",
    ".sql",
    ".css",
}
HTML_EXTS = {".html", ".htm", ".xhtml"}


def classify_media(filename: str, mime_type: str | None = None) -> tuple[str, str, str]:
    """Return (source_type, media_kind, normalized_mime)."""
    ext = Path(filename).suffix.lower()
    guessed = mime_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    guessed = guessed.split(";")[0].strip().lower()

    if ext in IMAGE_EXTS or guessed.startswith("image/"):
        return "media", "image", guessed if guessed.startswith("image/") else "image/png"
    if ext in AUDIO_EXTS or guessed.startswith("audio/"):
        return "media", "audio", guessed if guessed.startswith("audio/") else "audio/mpeg"
    if ext in VIDEO_EXTS or guessed.startswith("video/"):
        return "media", "video", guessed if guessed.startswith("video/") else "video/mp4"
    if ext in HTML_EXTS or guessed == "text/html":
        return "file", "webpage", "text/html"
    if ext in DOC_EXTS:
        return "file", "document", guessed
    if ext in TEXT_EXTS or guessed.startswith("text/"):
        return "file", "text", guessed if guessed.startswith("text/") else "text/plain"
    return "file", "document", guessed


def save_blob_bytes(blobs_dir: Path, filename: str, data: bytes) -> tuple[Path, str, int]:
    """Store bytes content-addressed by SHA-256 and return (path, sha256, byte_size)."""
    blobs_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(data).hexdigest()
    ext = Path(filename).suffix.lower()[:16]
    # Guard against weird characters in extension
    if not ext or not all(ch.isalnum() or ch == "." for ch in ext):
        ext = ".bin"
    dest = blobs_dir / f"{digest}{ext}"
    if not dest.exists():
        dest.write_bytes(data)
    return dest, digest, len(data)


def generate_image_thumbnail(image_path: Path, thumbs_dir: Path, sha256: str, max_size: int = 480) -> Path | None:
    """Create a lightweight WebP thumbnail for fast calm UI previews."""
    if image_path.suffix.lower() == ".svg":
        return None
    thumbs_dir.mkdir(parents=True, exist_ok=True)
    dest = thumbs_dir / f"{sha256}.webp"
    if dest.exists():
        return dest
    try:
        with Image.open(image_path) as img:
            img = img.convert("RGB")
            img.thumbnail((max_size, max_size))
            img.save(dest, format="WEBP", quality=82)
        return dest
    except Exception:
        return None


def parse_range_header(range_header: str | None, file_size: int) -> tuple[int, int] | None:
    """Parse an HTTP Range header like 'bytes=0-1023' into inclusive (start, end)."""
    if not range_header or not range_header.startswith("bytes="):
        return None
    spec = range_header[6:].split(",")[0].strip()
    if "-" not in spec:
        return None
    start_s, end_s = spec.split("-", 1)
    try:
        if not start_s and end_s:
            suffix = int(end_s)
            if suffix <= 0:
                return None
            return max(0, file_size - suffix), file_size - 1
        start = int(start_s)
        end = int(end_s) if end_s else file_size - 1
        if start < 0 or start >= file_size:
            return None
        end = min(end, file_size - 1)
        if end < start:
            return None
        return start, end
    except ValueError:
        return None
