"""Grounded Q&A synthesizer with strict verbatim citation links and optional OpenAI-compatible LLM."""

from __future__ import annotations

from typing import Any

import httpx

from know_tyi.config import Settings


def build_citations(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    citations: list[dict[str, Any]] = []
    for idx, hit in enumerate(hits, start=1):
        citations.append(
            {
                "index": idx,
                "item_id": hit["item_id"],
                "chunk_id": hit["chunk_id"],
                "item_title": hit["item_title"],
                "source_type": hit["source_type"],
                "source_uri": hit.get("source_uri", ""),
                "locator": hit.get("locator", ""),
                "verbatim_excerpt": hit.get("verbatim_excerpt") or hit.get("content", "")[:320],
                "score": float(hit.get("score", 0.0)),
            }
        )
    return citations


def synthesize_local_answer(question: str, hits: list[dict[str, Any]]) -> dict[str, Any]:
    """Generate a strictly grounded, zero-hallucination answer with inline [N] citations."""
    citations = build_citations(hits)
    if not citations:
        return {
            "answer_markdown": (
                f"未在当前知识库中找到与「{question}」直接相关的证据。\n\n"
                "建议：请先录入相关文档、网页或笔记，或切换为 `antigravity` 引擎由 Agent 深入核查。"
            ),
            "citations": [],
            "engine_used": "local",
            "grounded": False,
        }

    lines = [
        f"基于当前知识库检索到 **{len(citations)}** 条高相关原文证据，核心信息如下：",
        "",
    ]
    for c in citations:
        loc_part = f"（`{c['locator']}`）" if c["locator"] else ""
        excerpt = " ".join(c["verbatim_excerpt"].split())
        lines.append(f"- **[{c['index']}] {c['item_title']}**{loc_part}：{excerpt} [{c['index']}]")

    lines.extend(
        [
            "",
            "点击上方任意 `[编号]` 角标，可在右侧原件溯源抽屉查看逐字原文与定位信息。",
        ]
    )
    return {
        "answer_markdown": "\n".join(lines),
        "citations": citations,
        "engine_used": "local",
        "grounded": True,
    }


def synthesize_llm_answer(question: str, hits: list[dict[str, Any]], settings: Settings) -> dict[str, Any]:
    """Synthesize a concise answer using an optional OpenAI-compatible chat completions endpoint."""
    citations = build_citations(hits)
    if not settings.llm_base_url or not settings.llm_api_key or not settings.llm_model:
        return synthesize_local_answer(question, hits)
    if not citations:
        return synthesize_local_answer(question, hits)

    context_blocks = []
    for c in citations:
        context_blocks.append(
            f"[{c['index']}] 来源: {c['item_title']} | 定位: {c['locator']}\n{c['verbatim_excerpt']}"
        )
    system_prompt = (
        "你是严谨的知识库问答助手。只能依据提供的编号证据回答问题，"
        "每个关键事实必须附带 [编号] 引用。若证据不足请明确说明，严禁编造。"
    )
    user_prompt = f"问题：{question}\n\n证据：\n\n" + "\n\n".join(context_blocks)

    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    payload = {
        "model": settings.llm_model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": 0.2,
    }
    headers = {"Authorization": f"Bearer {settings.llm_api_key}"}
    with httpx.Client(timeout=45.0) as client:
        resp = client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        data = resp.json()
    answer = data["choices"][0]["message"]["content"].strip()
    return {
        "answer_markdown": answer,
        "citations": citations,
        "engine_used": "llm_api",
        "grounded": True,
    }
