"""Tests for CJK+English hybrid FTS5 + vector RRF search and verbatim excerpts."""

from pathlib import Path

from know_tyi.db import Database
from know_tyi.ingest.chunker import Section, split_sections_into_chunks
from know_tyi.search import cjk_tokenize, hybrid_search


def test_cjk_tokenize_emits_unigrams_bigrams_and_latin():
    tokens = cjk_tokenize("技术选型 KnowTyi 权限登录 API")
    assert "技术" in tokens
    assert "选型" in tokens
    assert "权限" in tokens
    assert "登录" in tokens
    assert "knowtyi" in tokens
    assert "api" in tokens


def test_hybrid_search_chinese_english_and_verbatim_excerpt(tmp_path: Path):
    db = Database(tmp_path / "search.db")
    it1 = db.create_item(
        title="技术选型报告",
        source_type="note",
        media_kind="text",
        status="ready",
        raw_text="KnowTyi 采用 SQLite WAL 与 CJK 混合检索，针对需要权限登录的链接提供三层采集方案。",
    )
    chunks1 = split_sections_into_chunks(
        [Section(heading="结论", locator="section:1", text=it1["title"] + "：KnowTyi 采用 SQLite WAL 与 CJK 混合检索，针对需要权限登录的链接提供三层采集方案。")]
    )
    db.replace_item_chunks(it1["id"], it1["title"], chunks1)

    it2 = db.create_item(
        title="Cooking Recipe",
        source_type="note",
        media_kind="text",
        status="ready",
        raw_text="Boil water and add noodles for five minutes with green onions.",
    )
    chunks2 = split_sections_into_chunks(
        [Section(heading="Steps", locator="section:1", text="Boil water and add noodles for five minutes with green onions.")]
    )
    db.replace_item_chunks(it2["id"], it2["title"], chunks2)

    hits_zh = hybrid_search(db, "权限登录", limit=5)
    assert hits_zh
    assert hits_zh[0]["item_id"] == it1["id"]
    assert "权限登录" in hits_zh[0]["verbatim_excerpt"]
    assert hits_zh[0]["locator"] == "section:1"

    hits_en = hybrid_search(db, "SQLite WAL", limit=5)
    assert hits_en
    assert hits_en[0]["item_id"] == it1["id"]

    # Special FTS5 characters must not crash search.
    hits_special = hybrid_search(db, 'NOT "OR" * () 选型', limit=5)
    assert isinstance(hits_special, list)
