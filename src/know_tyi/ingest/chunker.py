"""Structure-aware text chunker preserving verbatim excerpts and exact locators."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from know_tyi.search import build_local_vector, cjk_tokenize


@dataclass(slots=True)
class Section:
    heading: str
    locator: str
    text: str


def split_sections_into_chunks(
    sections: list[Section],
    *,
    chunk_size: int = 750,
    overlap: int = 100,
) -> list[dict[str, Any]]:
    """Convert extracted sections into indexed chunk dicts preserving original text."""
    results: list[dict[str, Any]] = []
    running_offset = 0

    for sec in sections:
        body = sec.text.replace("\r\n", "\n").replace("\r", "\n").strip()
        if not body:
            continue
        if len(body) <= chunk_size:
            c_start = running_offset
            c_end = c_start + len(body)
            results.append(_make_chunk_record(sec.heading, sec.locator, c_start, c_end, body))
            running_offset = c_end + 2
            continue

        # Split long section preferring paragraph / newline / sentence boundaries.
        pos = 0
        part_idx = 1
        while pos < len(body):
            target_end = min(len(body), pos + chunk_size)
            if target_end < len(body):
                window = body[pos:target_end]
                cut = max(
                    window.rfind("\n\n"),
                    window.rfind("\n"),
                    window.rfind("。"),
                    window.rfind(". "),
                    window.rfind("；"),
                )
                if cut >= chunk_size // 2:
                    target_end = pos + cut + 1
            segment = body[pos:target_end].strip()
            if segment:
                loc = f"{sec.locator}#{part_idx}" if sec.locator else f"offset:{running_offset + pos}-{running_offset + target_end}"
                results.append(
                    _make_chunk_record(
                        sec.heading,
                        loc,
                        running_offset + pos,
                        running_offset + target_end,
                        segment,
                    )
                )
                part_idx += 1
            if target_end >= len(body):
                break
            pos = max(pos + 1, target_end - overlap)
        running_offset += len(body) + 2

    return results


def _make_chunk_record(
    heading: str,
    locator: str,
    char_start: int,
    char_end: int,
    content: str,
) -> dict[str, Any]:
    token_source = f"{heading}\n{content}" if heading else content
    return {
        "heading": heading.strip()[:200],
        "locator": locator.strip()[:120],
        "char_start": char_start,
        "char_end": char_end,
        "content": content,
        "fts_tokens": cjk_tokenize(token_source),
        "vector": build_local_vector(token_source),
    }


def make_summary(text: str, max_len: int = 240) -> str:
    collapsed = " ".join(text.split())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[:max_len].rstrip() + "..."
