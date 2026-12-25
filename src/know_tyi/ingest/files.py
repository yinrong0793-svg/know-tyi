"""Pure-Python picklable multimodal file extractor supporting docs, text, HTML, images, and A/V."""

from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

from bs4 import BeautifulSoup
from docx import Document as DocxDocument
from openpyxl import load_workbook
from PIL import ExifTags, Image
from pptx import Presentation
from pypdf import PdfReader

from know_tyi.ingest.chunker import Section, make_summary, split_sections_into_chunks
from know_tyi.ingest.media import classify_media, generate_image_thumbnail


def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:
            continue
    return raw.decode("utf-8", errors="replace")


def _extract_markdown_sections(text: str) -> list[Section]:
    lines = text.splitlines()
    sections: list[Section] = []
    heading = "正文"
    buf: list[str] = []
    idx = 1
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("#"):
            if buf:
                sections.append(Section(heading=heading, locator=f"section:{idx}", text="\n".join(buf)))
                buf = []
                idx += 1
            heading = stripped.lstrip("#").strip() or f"章节 {idx}"
        else:
            buf.append(line)
    if buf:
        sections.append(Section(heading=heading, locator=f"section:{idx}", text="\n".join(buf)))
    return sections or [Section(heading="正文", locator="section:1", text=text)]


def _extract_html(raw: bytes) -> tuple[str, list[Section]]:
    soup = BeautifulSoup(_decode_text(raw), "html.parser")
    for tag in soup(["script", "style", "noscript", "nav", "footer", "svg"]):
        tag.decompose()
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    main = soup.find("main") or soup.find("article") or soup.body or soup
    text = main.get_text("\n", strip=True)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return title, [Section(heading=title or "网页正文", locator="page:1", text="\n".join(lines))]


def _extract_pdf(path: Path) -> tuple[list[Section], dict[str, Any]]:
    reader = PdfReader(str(path))
    sections: list[Section] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            page_text = (page.extract_text() or "").strip()
        except Exception:
            page_text = ""
        if page_text:
            sections.append(Section(heading=f"第 {idx} 页", locator=f"page:{idx}", text=page_text))
    meta = {"page_count": len(reader.pages)}
    if not sections:
        sections.append(
            Section(
                heading="PDF 元信息",
                locator="page:1",
                text=f"PDF 文件共 {len(reader.pages)} 页，未检测到可直接提取的文本层（可能为扫描件，建议交由 Agent 执行 OCR/视觉解析）。",
            )
        )
        meta["needs_agent_enrichment"] = True
    return sections, meta


def _extract_docx(path: Path) -> tuple[list[Section], dict[str, Any]]:
    doc = DocxDocument(str(path))
    sections: list[Section] = []
    heading = "文档正文"
    buf: list[str] = []
    sec_idx = 1

    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        style_name = (para.style.name if para.style else "").lower()
        if "heading" in style_name or "title" in style_name:
            if buf:
                sections.append(Section(heading=heading, locator=f"section:{sec_idx}", text="\n".join(buf)))
                buf = []
                sec_idx += 1
            heading = text
        else:
            buf.append(text)
    if buf:
        sections.append(Section(heading=heading, locator=f"section:{sec_idx}", text="\n".join(buf)))

    for t_idx, table in enumerate(doc.tables, start=1):
        rows_md: list[str] = []
        for row in table.rows:
            cells = [" ".join(c.text.split()) for c in row.cells]
            rows_md.append(" | ".join(cells))
        if rows_md:
            sections.append(Section(heading=f"表格 {t_idx}", locator=f"table:{t_idx}", text="\n".join(rows_md)))

    return sections, {"paragraphs": len(doc.paragraphs), "tables": len(doc.tables)}


def _extract_xlsx(path: Path) -> tuple[list[Section], dict[str, Any]]:
    wb = load_workbook(filename=str(path), read_only=True, data_only=True)
    sections: list[Section] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows_md: list[str] = []
            for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
                if r_idx > 250:
                    rows_md.append("...（超出前 250 行预览）")
                    break
                values = ["" if v is None else str(v).strip() for v in row]
                if any(values):
                    rows_md.append(" | ".join(values))
            if rows_md:
                sections.append(
                    Section(heading=f"工作表 {sheet_name}", locator=f"sheet:{sheet_name}", text="\n".join(rows_md))
                )
        meta = {"sheets": list(wb.sheetnames)}
    finally:
        wb.close()
    return sections, meta


def _extract_pptx(path: Path) -> tuple[list[Section], dict[str, Any]]:
    prs = Presentation(str(path))
    sections: list[Section] = []
    for idx, slide in enumerate(prs.slides, start=1):
        parts: list[str] = []
        for shape in slide.shapes:
            if shape.has_text_frame:
                txt = shape.text_frame.text.strip()
                if txt:
                    parts.append(txt)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append(f"[备注] {notes}")
        if parts:
            sections.append(Section(heading=f"幻灯片 {idx}", locator=f"slide:{idx}", text="\n".join(parts)))
    return sections, {"slide_count": len(prs.slides)}


def _extract_image(path: Path, filename: str, thumbs_dir: Path | None, sha256: str) -> tuple[list[Section], dict[str, Any]]:
    meta: dict[str, Any] = {"needs_agent_enrichment": True, "has_thumb": False}
    lines = [f"图片文件: {filename}"]
    if path.suffix.lower() != ".svg":
        try:
            with Image.open(path) as img:
                meta["width"] = img.width
                meta["height"] = img.height
                meta["format"] = img.format or ""
                meta["mode"] = img.mode
                lines.append(f"分辨率: {img.width}x{img.height} ({img.format or 'UNKNOWN'}, {img.mode})")
                exif_raw = img.getexif()
                exif_dict: dict[str, str] = {}
                if exif_raw:
                    for tag_id, val in exif_raw.items():
                        tag_name = ExifTags.TAGS.get(tag_id, str(tag_id))
                        if tag_name in {"Make", "Model", "DateTime", "Orientation", "Software"}:
                            exif_dict[tag_name] = str(val)[:120]
                if exif_dict:
                    meta["exif"] = exif_dict
                    lines.append("EXIF: " + ", ".join(f"{k}={v}" for k, v in exif_dict.items()))
        except Exception as exc:
            meta["image_error"] = str(exc)
        if thumbs_dir and sha256:
            thumb = generate_image_thumbnail(path, thumbs_dir, sha256)
            meta["has_thumb"] = thumb is not None
    lines.append("说明: 已生成缩略图并入队 media_analyze 任务，等待视觉 Agent 提取 OCR 文字与图像内容描述。")
    return [Section(heading="图片元数据", locator="media:image", text="\n".join(lines))], meta


def _extract_av(path: Path, filename: str, media_kind: str) -> tuple[list[Section], dict[str, Any]]:
    byte_size = path.stat().st_size
    meta: dict[str, Any] = {"needs_agent_enrichment": True, "byte_size": byte_size}
    lines = [
        f"{'音频' if media_kind == 'audio' else '视频'}文件: {filename}",
        f"文件大小: {byte_size / 1024:.1f} KB",
    ]
    if path.suffix.lower() == ".wav":
        try:
            with wave.open(str(path), "rb") as wf:
                channels = wf.getnchannels()
                rate = wf.getframerate()
                frames = wf.getnframes()
                duration = round(frames / float(rate), 2) if rate else 0.0
                meta.update({"channels": channels, "sample_rate": rate, "duration_seconds": duration})
                lines.append(f"音频参数: {duration}s, {rate}Hz, {channels} 声道")
        except Exception:
            pass
    lines.append("说明: 支持网页在线播放，已入队 media_analyze 任务等待 Agent 执行转写与摘要。")
    return [Section(heading="媒体元数据", locator=f"media:{media_kind}", text="\n".join(lines))], meta


def extract_file_payload(
    file_path: str,
    filename: str,
    mime_type: str = "",
    thumbs_dir: str = "",
    sha256: str = "",
) -> dict[str, Any]:
    """Top-level picklable extractor suitable for Windows spawn ProcessPoolExecutor."""
    path = Path(file_path)
    ext = path.suffix.lower()
    source_type, media_kind, normalized_mime = classify_media(filename, mime_type)
    title = Path(filename).stem.replace("_", " ").replace("-", " ").strip() or filename
    meta: dict[str, Any] = {"filename": filename, "extension": ext}
    needs_agent = False

    if media_kind == "image":
        t_dir = Path(thumbs_dir) if thumbs_dir else None
        sections, extra = _extract_image(path, filename, t_dir, sha256)
        meta.update(extra)
        needs_agent = bool(extra.get("needs_agent_enrichment"))
    elif media_kind in {"audio", "video"}:
        sections, extra = _extract_av(path, filename, media_kind)
        meta.update(extra)
        needs_agent = bool(extra.get("needs_agent_enrichment"))
    elif ext in {".html", ".htm", ".xhtml"} or normalized_mime == "text/html":
        html_title, sections = _extract_html(path.read_bytes())
        if html_title:
            title = html_title
    elif ext == ".pdf":
        sections, extra = _extract_pdf(path)
        meta.update(extra)
        needs_agent = bool(extra.get("needs_agent_enrichment"))
    elif ext == ".docx":
        sections, extra = _extract_docx(path)
        meta.update(extra)
    elif ext == ".xlsx":
        sections, extra = _extract_xlsx(path)
        meta.update(extra)
    elif ext == ".pptx":
        sections, extra = _extract_pptx(path)
        meta.update(extra)
    else:
        raw_text = _decode_text(path.read_bytes())
        if ext in {".md", ".markdown"}:
            sections = _extract_markdown_sections(raw_text)
        else:
            sections = [Section(heading=filename, locator="section:1", text=raw_text)]

    chunks = split_sections_into_chunks(sections)
    full_text = "\n\n".join(
        f"{s.heading}\n{s.text}".strip() if s.heading and s.heading not in s.text else s.text
        for s in sections
        if s.text.strip()
    )
    summary = make_summary(full_text)

    return {
        "title": title,
        "source_type": source_type,
        "media_kind": media_kind,
        "mime_type": normalized_mime,
        "raw_text": full_text,
        "summary": summary,
        "chunks": chunks,
        "metadata": meta,
        "needs_agent_enrichment": needs_agent,
    }
