"""Tests for real binary multimodal file extraction and login-wall detection."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

from docx import Document as DocxDocument
from openpyxl import Workbook
from PIL import Image
from pptx import Presentation
from pypdf import PdfWriter

from know_tyi.ingest.files import extract_file_payload
from know_tyi.ingest.urls import detect_login_wall


def _make_minimal_wav(path: Path) -> None:
    sample_rate = 8000
    duration_s = 0.25
    frames = int(sample_rate * duration_s)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        data = b"".join(struct.pack("<h", int(1000 * math.sin(2 * math.pi * 440 * i / sample_rate))) for i in range(frames))
        wf.writeframes(data)


def test_extract_docx_xlsx_pptx_pdf_md_html(tmp_path: Path):
    # DOCX
    docx_path = tmp_path / "report.docx"
    doc = DocxDocument()
    doc.add_heading("项目总览", level=1)
    doc.add_paragraph("这是用于验证 DOCX 解析的测试段落。")
    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "模块"
    table.cell(0, 1).text = "状态"
    table.cell(1, 0).text = "检索"
    table.cell(1, 1).text = "就绪"
    doc.save(str(docx_path))
    res_docx = extract_file_payload(str(docx_path), "report.docx")
    assert "项目总览" in res_docx["raw_text"]
    assert "检索 | 就绪" in res_docx["raw_text"]

    # XLSX
    xlsx_path = tmp_path / "metrics.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = "Sales"
    ws.append(["Quarter", "Revenue"])
    ws.append(["Q1", 1200])
    wb.save(str(xlsx_path))
    res_xlsx = extract_file_payload(str(xlsx_path), "metrics.xlsx")
    assert "Q1 | 1200" in res_xlsx["raw_text"]
    assert any(c["locator"].startswith("sheet:Sales") for c in res_xlsx["chunks"])

    # PPTX
    pptx_path = tmp_path / "deck.pptx"
    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[1])
    slide.shapes.title.text = "架构设计"
    slide.placeholders[1].text = "支持多子会话并发消费"
    prs.save(str(pptx_path))
    res_pptx = extract_file_payload(str(pptx_path), "deck.pptx")
    assert "架构设计" in res_pptx["raw_text"]
    assert any(c["locator"].startswith("slide:1") for c in res_pptx["chunks"])

    # PDF (blank page triggers OCR/agent enrichment flag safely)
    pdf_path = tmp_path / "blank.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    with pdf_path.open("wb") as fh:
        writer.write(fh)
    res_pdf = extract_file_payload(str(pdf_path), "blank.pdf")
    assert res_pdf["metadata"]["page_count"] == 1
    assert res_pdf["needs_agent_enrichment"] is True

    # Markdown
    md_path = tmp_path / "notes.md"
    md_path.write_text("# 标题一\n第一段内容\n# 标题二\n第二段内容\n", encoding="utf-8")
    res_md = extract_file_payload(str(md_path), "notes.md")
    assert len(res_md["chunks"]) == 2

    # HTML
    html_path = tmp_path / "page.html"
    html_path.write_text("<html><head><title>示例网页</title><style>.x{}</style></head><body><main>有效正文内容</main><script>alert(1)</script></body></html>", encoding="utf-8")
    res_html = extract_file_payload(str(html_path), "page.html")
    assert res_html["title"] == "示例网页"
    assert "有效正文内容" in res_html["raw_text"]
    assert "alert" not in res_html["raw_text"]


def test_extract_image_and_wav_enqueues_agent_enrichment(tmp_path: Path):
    img_path = tmp_path / "sample.png"
    Image.new("RGB", (120, 80), color=(37, 99, 235)).save(img_path)
    thumbs = tmp_path / "thumbs"
    res_img = extract_file_payload(str(img_path), "sample.png", thumbs_dir=str(thumbs), sha256="abc123")
    assert res_img["media_kind"] == "image"
    assert res_img["metadata"]["width"] == 120
    assert res_img["metadata"]["has_thumb"] is True
    assert (thumbs / "abc123.webp").exists()
    assert res_img["needs_agent_enrichment"] is True

    wav_path = tmp_path / "tone.wav"
    _make_minimal_wav(wav_path)
    res_wav = extract_file_payload(str(wav_path), "tone.wav")
    assert res_wav["media_kind"] == "audio"
    assert res_wav["metadata"]["sample_rate"] == 8000
    assert res_wav["needs_agent_enrichment"] is True


def test_detect_login_wall_cases():
    auth, reason = detect_login_wall(401, "https://internal.example/doc", "")
    assert auth is True and "401" in reason

    auth, _ = detect_login_wall(200, "https://accounts.example.com/signin?next=/doc", "<html></html>")
    assert auth is True

    auth, _ = detect_login_wall(200, "https://portal.example/app", "<html><body><form><input type='password'/></form></body></html>")
    assert auth is True

    auth, _ = detect_login_wall(200, "https://docs.example/guide", "<html><body>" + "公开文档正文" * 80 + "</body></html>")
    assert auth is False
