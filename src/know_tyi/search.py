"""CJK-aware hybrid search combining SQLite FTS5 BM25 and local L2 vector similarity via RRF."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from know_tyi.db import Database, json_loads

_CJK_RUN_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]+")
_LATIN_TOKEN_RE = re.compile(r"[A-Za-z0-9_+#.-]{2,}")
_STOPWORDS = frozenset(
    {
        "the",
        "and",
        "for",
        "that",
        "this",
        "with",
        "from",
        "are",
        "was",
        "were",
        "been",
        "have",
        "has",
        "had",
        "not",
        "but",
        "you",
        "your",
        "can",
        "will",
        "into",
        "about",
        "what",
        "which",
        "when",
        "where",
        "how",
        "why",
        "的",
        "了",
        "和",
        "是",
        "在",
        "有",
        "就",
        "不",
        "也",
        "都",
        "吗",
        "呢",
        "啊",
    }
)


def extract_terms(text: str) -> list[str]:
    """Extract normalized Latin/number tokens and CJK unigrams + bigrams."""
    if not text:
        return []
    terms: list[str] = []
    for match in _LATIN_TOKEN_RE.findall(text.lower()):
        cleaned = match.strip("._-+")
        if len(cleaned) >= 2 and cleaned not in _STOPWORDS:
            terms.append(cleaned)
    for run in _CJK_RUN_RE.findall(text):
        length = len(run)
        for i in range(length):
            ch = run[i]
            if ch not in _STOPWORDS:
                terms.append(ch)
            if i + 1 < length:
                terms.append(run[i : i + 2])
    return terms


def cjk_tokenize(text: str) -> str:
    """Space-delimited token stream suitable for SQLite FTS5 unicode61 indexing."""
    return " ".join(extract_terms(text))


def build_local_vector(text: str, max_features: int = 96) -> dict[str, float]:
    """Build a deterministic L2-normalized sparse TF weight vector with bigram emphasis."""
    terms = extract_terms(text)
    if not terms:
        return {}
    counts: Counter[str] = Counter(terms)
    weighted: list[tuple[str, float]] = []
    for term, freq in counts.items():
        # Give bigrams and multi-char Latin terms higher weight than single CJK chars.
        boost = 1.6 if len(term) >= 2 else 0.7
        weighted.append((term, (1.0 + math.log(freq)) * boost))
    weighted.sort(key=lambda item: (-item[1], item[0]))
    top = weighted[:max_features]
    norm = math.sqrt(sum(w * w for _, w in top)) or 1.0
    return {term: round(w / norm, 4) for term, w in top}


def cosine_similarity(vec_a: dict[str, float], vec_b: dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    dot = 0.0
    for key, val in vec_a.items():
        other = vec_b.get(key)
        if other is not None:
            dot += val * other
    return dot


def _build_safe_fts_query(query: str) -> str:
    """Sanitize user query into a safe FTS5 OR expression avoiding syntax errors."""
    terms = extract_terms(query)
    if not terms:
        return ""
    # Prefer bigrams & Latin tokens first, keep unique up to 24 tokens
    seen: set[str] = set()
    ordered = sorted(terms, key=lambda t: (0 if len(t) >= 2 else 1, t))
    safe_tokens: list[str] = []
    for tok in ordered:
        if tok in seen:
            continue
        seen.add(tok)
        escaped = tok.replace('"', '""')
        safe_tokens.append(f'"{escaped}"')
        if len(safe_tokens) >= 24:
            break
    return " OR ".join(safe_tokens)


def make_verbatim_excerpt(content: str, query: str, max_len: int = 360) -> str:
    """Extract a verbatim substring anchored near the best matching query term."""
    text = content.strip()
    if len(text) <= max_len:
        return text
    lower_text = text.lower()
    terms = sorted(set(extract_terms(query)), key=lambda t: (-len(t), t))
    best_pos = -1
    for term in terms:
        pos = lower_text.find(term.lower())
        if pos != -1:
            best_pos = pos
            break
    if best_pos == -1:
        return text[:max_len].rstrip() + "..."
    start = max(0, best_pos - max_len // 3)
    end = min(len(text), start + max_len)
    start = max(0, end - max_len)
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(text) else ""
    return f"{prefix}{text[start:end].strip()}{suffix}"


def hybrid_search(
    db: Database,
    query: str,
    *,
    collection_id: str | None = None,
    source_type: str | None = None,
    media_kind: str | None = None,
    status: str | None = None,
    item_ids: list[str] | None = None,
    limit: int = 10,
    rrf_k: int = 60,
) -> list[dict[str, Any]]:
    """Run FTS5 BM25 + sparse local vector cosine search and fuse via RRF."""
    cleaned_query = query.strip()
    if not cleaned_query:
        return []

    filters = ["1=1"]
    filter_params: list[Any] = []
    if collection_id:
        filters.append("i.collection_id = ?")
        filter_params.append(collection_id)
    if source_type:
        filters.append("i.source_type = ?")
        filter_params.append(source_type)
    if media_kind:
        filters.append("i.media_kind = ?")
        filter_params.append(media_kind)
    if status:
        filters.append("i.status = ?")
        filter_params.append(status)
    if item_ids:
        placeholders = ",".join("?" for _ in item_ids)
        filters.append(f"i.id IN ({placeholders})")
        filter_params.extend(item_ids)
    where_sql = " AND ".join(filters)

    # 1. FTS5 BM25 retrieval (scalable two-stage candidate selection for giant KBs)
    fts_ranks: dict[str, int] = {}
    fts_query = _build_safe_fts_query(cleaned_query)
    if fts_query:
        sql = f"""
            SELECT c.id AS chunk_id, bm25(chunks_fts, 2.0, 1.5, 1.0) AS rank_score
            FROM chunks_fts
            JOIN chunks c ON c.id = chunks_fts.chunk_id
            JOIN items i ON i.id = c.item_id
            WHERE chunks_fts MATCH ? AND {where_sql}
            ORDER BY rank_score ASC
            LIMIT 250
        """
        try:
            rows = db.query_all(sql, (fts_query, *filter_params))
            for idx, r in enumerate(rows, start=1):
                fts_ranks[r["chunk_id"]] = idx
        except Exception:
            fts_ranks = {}

    # 2. Vector cosine similarity retrieval over FTS candidates (+ bounded recent fallback when FTS is sparse)
    q_vec = build_local_vector(cleaned_query)
    vec_scores: list[tuple[str, float]] = []
    chunk_meta: dict[str, dict[str, Any]] = {}

    candidate_rows: list[Any] = []
    if fts_ranks:
        fts_ids = list(fts_ranks.keys())
        ph = ",".join("?" for _ in fts_ids)
        candidate_rows.extend(
            db.query_all(
                f"""
                SELECT c.id AS chunk_id, c.item_id, c.heading, c.locator, c.content, c.vector_json,
                       i.title AS item_title, i.collection_id, i.source_type, i.media_kind, i.source_uri
                FROM chunks c
                JOIN items i ON i.id = c.item_id
                WHERE c.id IN ({ph})
                """,
                tuple(fts_ids),
            )
        )
    if len(fts_ranks) < 60:
        seen_ids = set(fts_ranks.keys())
        fallback_rows = db.query_all(
            f"""
            SELECT c.id AS chunk_id, c.item_id, c.heading, c.locator, c.content, c.vector_json,
                   i.title AS item_title, i.collection_id, i.source_type, i.media_kind, i.source_uri
            FROM chunks c
            JOIN items i ON i.id = c.item_id
            WHERE {where_sql}
            ORDER BY c.rowid DESC
            LIMIT 400
            """,
            tuple(filter_params),
        )
        for fr in fallback_rows:
            if fr["chunk_id"] not in seen_ids:
                candidate_rows.append(fr)

    for r in candidate_rows:
        cid = r["chunk_id"]
        chunk_meta[cid] = {
            "chunk_id": cid,
            "item_id": r["item_id"],
            "item_title": r["item_title"],
            "collection_id": r["collection_id"],
            "source_type": r["source_type"],
            "media_kind": r["media_kind"],
            "source_uri": r["source_uri"],
            "heading": r["heading"],
            "locator": r["locator"],
            "content": r["content"],
        }
        c_vec = json_loads(r["vector_json"], {})
        sim = cosine_similarity(q_vec, c_vec)
        if sim > 0.01:
            vec_scores.append((cid, sim))

    vec_scores.sort(key=lambda item: -item[1])
    vec_ranks: dict[str, int] = {cid: idx for idx, (cid, _) in enumerate(vec_scores[:80], start=1)}

    # 3. Direct substring fallback (guarantees exact title/phrase matches surface)
    q_lower = cleaned_query.lower()
    exact_hits: set[str] = set()
    for cid, meta in chunk_meta.items():
        if q_lower in meta["content"].lower() or q_lower in meta["item_title"].lower():
            exact_hits.add(cid)

    # 4. RRF fusion
    candidate_ids = set(fts_ranks) | set(vec_ranks) | exact_hits
    scored: list[tuple[str, float]] = []
    for cid in candidate_ids:
        if cid not in chunk_meta:
            continue
        score = 0.0
        if cid in fts_ranks:
            score += 1.0 / (rrf_k + fts_ranks[cid])
        if cid in vec_ranks:
            score += 1.0 / (rrf_k + vec_ranks[cid])
        if cid in exact_hits:
            score += 0.015
        scored.append((cid, score))

    scored.sort(key=lambda item: -item[1])
    results: list[dict[str, Any]] = []
    for cid, score in scored[:limit]:
        meta = chunk_meta[cid]
        fr = fts_ranks.get(cid)
        vr = vec_ranks.get(cid)
        if fr and vr:
            reason = "hybrid"
        elif cid in exact_hits and not fr and not vr:
            reason = "exact"
        elif fr:
            reason = "fts5"
        else:
            reason = "vector"
        results.append(
            {
                "chunk_id": cid,
                "item_id": meta["item_id"],
                "item_title": meta["item_title"],
                "collection_id": meta["collection_id"],
                "source_type": meta["source_type"],
                "media_kind": meta["media_kind"],
                "source_uri": meta["source_uri"],
                "heading": meta["heading"],
                "locator": meta["locator"],
                "verbatim_excerpt": make_verbatim_excerpt(meta["content"], cleaned_query),
                "content": meta["content"],
                "score": round(score, 5),
                "fts_rank": fr,
                "vec_rank": vr,
                "match_reason": reason,
            }
        )
    return results
