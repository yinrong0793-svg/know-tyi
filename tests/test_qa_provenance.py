"""Tests for grounded local Q&A citations and async external agent Q&A completion."""

from pathlib import Path

from know_tyi.db import Database
from know_tyi.ingest.chunker import Section, split_sections_into_chunks
from know_tyi.qa.synthesizer import synthesize_local_answer
from know_tyi.queue.events import EventBus
from know_tyi.queue.manager import TaskManager
from know_tyi.search import hybrid_search


def test_local_grounded_qa_with_citations_and_insufficient_evidence(tmp_path: Path):
    db = Database(tmp_path / "qa.db")
    item = db.create_item(
        title="部署手册",
        source_type="note",
        media_kind="text",
        status="ready",
        raw_text="KnowTyi 默认监听 127.0.0.1:8765，无需 Docker。",
    )
    chunks = split_sections_into_chunks([Section(heading="端口", locator="section:1", text="KnowTyi 默认监听 127.0.0.1:8765，无需 Docker。")])
    db.replace_item_chunks(item["id"], item["title"], chunks)

    hits = hybrid_search(db, "默认监听端口", limit=4)
    ans = synthesize_local_answer("默认监听端口", hits)
    assert ans["grounded"] is True
    assert "[1]" in ans["answer_markdown"]
    assert ans["citations"][0]["item_id"] == item["id"]
    assert "8765" in ans["citations"][0]["verbatim_excerpt"]

    empty_ans = synthesize_local_answer("量子计算超导比特", [])
    assert empty_ans["grounded"] is False
    assert empty_ans["citations"] == []


def test_async_agent_qa_completion(tmp_path: Path):
    db = Database(tmp_path / "qa_agent.db")
    tm = TaskManager(db, EventBus())
    qa = db.create_qa_session(question="总结核心方案", engine="antigravity")
    task = tm.enqueue(task_type="qa", execution_target="agent", qa_id=qa["id"], payload={"question": "总结核心方案"})
    db.update_qa_session(qa["id"], task_id=task["id"])

    claimed = tm.claim(worker_id="agy-w1", worker_kind="antigravity_session", execution_targets=["agent"])
    assert claimed["id"] == task["id"]
    tm.complete(
        task["id"],
        {
            "answer_markdown": "采用 SQLite WAL + 并发子会话方案 [1]。",
            "citations": [
                {
                    "index": 1,
                    "item_id": "itm_1",
                    "chunk_id": "chk_1",
                    "item_title": "架构说明",
                    "source_type": "note",
                    "source_uri": "",
                    "locator": "section:1",
                    "verbatim_excerpt": "SQLite WAL + 并发子会话方案",
                    "score": 0.9,
                }
            ],
            "engine_used": "antigravity",
        },
        worker_id="agy-w1",
    )
    updated_qa = db.get_qa_session(qa["id"])
    assert updated_qa["status"] == "completed"
    assert updated_qa["worker_info"]["engine_used"] == "antigravity"
    assert len(updated_qa["citations"]) == 1
