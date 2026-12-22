"""会议记录导出：Markdown（零依赖）与 Word（可选 python-docx）。"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from ..i18n import I18n
from .minutes import format_time


class ExportError(Exception):
    pass


def _labels(i18n: Optional[I18n]) -> I18n:
    return i18n or I18n("zh-CN")


def _seg_field(seg, key, default=""):
    if isinstance(seg, dict):
        return seg.get(key, default)
    return getattr(seg, key, default)


def _one_line(text) -> str:
    return " ".join(str(text or "").split())


def render_markdown(minutes: dict, segments, *, title: str = "",
                    i18n: Optional[I18n] = None, include_transcript: bool = True) -> str:
    t = _labels(i18n)
    minutes = minutes or {}
    topic = minutes.get("topic") or title or t.t("minutes.topic")
    lines: list[str] = [f"# {topic}", ""]

    if minutes.get("time"):
        lines.append(f"- **{t.t('minutes.time')}**: {minutes['time']}")
    participants = minutes.get("participants") or []
    if participants:
        lines.append(f"- **{t.t('minutes.participants')}**: {', '.join(str(p) for p in participants)}")
    if minutes.get("summary"):
        lines += ["", f"## {t.t('minutes.summary')}", "", str(minutes["summary"])]

    def bullets(key: str, title_key: str) -> None:
        items = minutes.get(key) or []
        lines.extend(["", f"## {t.t(title_key)}", ""])
        if not items:
            lines.append(t.t("minutes.none"))
            return
        for item in items:
            lines.append(f"- {_one_line(item)}")

    bullets("agenda", "minutes.agenda")
    bullets("discussion", "minutes.discussion")
    bullets("decisions", "minutes.decisions")

    lines += ["", f"## {t.t('minutes.todos')}", ""]
    todos = minutes.get("todos") or []
    if not todos:
        lines.append(t.t("minutes.none"))
    else:
        lines.append(f"| {t.t('minutes.owner')} | {t.t('minutes.task')} | {t.t('minutes.deadline')} |")
        lines.append("| --- | --- | --- |")
        for item in todos:
            if isinstance(item, dict):
                owner = _one_line(item.get("owner", "")).replace("|", "/")
                task = _one_line(item.get("task", "")).replace("|", "/")
                deadline = _one_line(item.get("deadline", "")).replace("|", "/")
            else:
                owner, task, deadline = "", _one_line(item).replace("|", "/"), ""
            lines.append(f"| {owner} | {task} | {deadline} |")
    bullets("risks", "minutes.risks")

    if include_transcript:
        lines += ["", f"## {t.t('minutes.transcript')}", ""]
        for seg in segments or []:
            start = float(_seg_field(seg, "t_start", 0.0) or 0.0)
            speaker = str(_seg_field(seg, "speaker", "") or "").strip() or "Speaker"
            source = _one_line(_seg_field(seg, "source_text", ""))
            translated = _one_line(_seg_field(seg, "translated_text", ""))
            flags = []
            if _seg_field(seg, "important", False):
                flags.append("★")
            if _seg_field(seg, "uncertain", False):
                flags.append("?")
            if _seg_field(seg, "corrected", False):
                flags.append("✎")
            flag = (" " + "".join(flags)) if flags else ""
            lines.append(f"- `[{format_time(start)}]` **{speaker}**{flag}: {source}")
            if translated and translated != source:
                lines.append(f"  - → {translated}")
    return "\n".join(lines).rstrip() + "\n"


def write_markdown(path: str | Path, content: str) -> Path:
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(content, encoding="utf-8")
    return out


def export_docx(path: str | Path, minutes: dict, segments, *, title: str = "",
                i18n: Optional[I18n] = None) -> Path:
    try:
        from docx import Document  # type: ignore
    except Exception as exc:
        t = _labels(i18n)
        raise ExportError(t.t("export.docx_missing")) from exc
    t = _labels(i18n)
    minutes = minutes or {}
    doc = Document()
    doc.add_heading(minutes.get("topic") or title or t.t("minutes.topic"), level=0)
    if minutes.get("time"):
        doc.add_paragraph(f"{t.t('minutes.time')}: {minutes['time']}")
    if minutes.get("participants"):
        doc.add_paragraph(f"{t.t('minutes.participants')}: {', '.join(map(str, minutes['participants']))}")
    if minutes.get("summary"):
        doc.add_heading(t.t("minutes.summary"), level=1)
        doc.add_paragraph(str(minutes["summary"]))
    for key, key_title in (("agenda", "minutes.agenda"), ("discussion", "minutes.discussion"),
                           ("decisions", "minutes.decisions")):
        doc.add_heading(t.t(key_title), level=1)
        items = minutes.get(key) or []
        for item in items:
            doc.add_paragraph(str(item), style="List Bullet")
        if not items:
            doc.add_paragraph(t.t("minutes.none"))
    doc.add_heading(t.t("minutes.todos"), level=1)
    todos = minutes.get("todos") or []
    if todos:
        table = doc.add_table(rows=1, cols=3)
        hdr = table.rows[0].cells
        hdr[0].text = t.t("minutes.owner")
        hdr[1].text = t.t("minutes.task")
        hdr[2].text = t.t("minutes.deadline")
        for item in todos:
            if isinstance(item, dict):
                row = (item.get("owner", ""), item.get("task", ""), item.get("deadline", ""))
            else:
                row = ("", str(item), "")
            cells = table.add_row().cells
            for i, value in enumerate(row):
                cells[i].text = str(value or "")
    else:
        doc.add_paragraph(t.t("minutes.none"))
    doc.add_heading(t.t("minutes.risks"), level=1)
    for item in minutes.get("risks") or []:
        doc.add_paragraph(str(item), style="List Bullet")
    if not (minutes.get("risks") or []):
        doc.add_paragraph(t.t("minutes.none"))
    doc.add_heading(t.t("minutes.transcript"), level=1)
    for seg in segments or []:
        start = float(_seg_field(seg, "t_start", 0.0) or 0.0)
        speaker = str(_seg_field(seg, "speaker", "") or "").strip() or "Speaker"
        source = str(_seg_field(seg, "source_text", "") or "")
        translated = str(_seg_field(seg, "translated_text", "") or "")
        doc.add_paragraph(f"[{format_time(start)}] {speaker}: {source}")
        if translated and translated != source:
            doc.add_paragraph(f"→ {translated}")
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out))
    return out