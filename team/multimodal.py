"""成员多模态能力层：每人一副独立嗓子、能听语音、能看屏幕与图片。

设计目标（2026-12-28 老板要求「团队和每个成员都有多模态，完善语音和视觉」）：
* 语音输出：29 人每人一张固定嗓音卡（Windows SAPI 底音 + 基频/共振峰/倾斜参数），
  不新增模型、不吃显存；`voice.profile(mid)` 按需生成并落盘到
  ``D:\\AmikaNG\\memory\\team\\voices\\<id>.json``。
* 语音输入：复用 `voice.transcribe` 的 vosk 离线多语种模型（zh/en/ru/de/es/fr/ja/ko），
  本机录音或直聊台上传的 wav 都在本地转写，不外发。
* 视觉输入：本机没有可用的多模态云端通道（网关会把图片占位成 `[图片]`），
  因此走真实可验证的本地视觉：Windows OCR 文字识别 + 图像结构分析
  （尺寸/类型判断/主色/亮度/清晰度/人脸检测/二维码解码）。不宣称不存在的
  「通用物体识别」能力，拿不到的就明确写拿不到。
* 每个成员一张多模态能力卡，落盘到 ``D:\\AmikaNG\\memory\\team\\multimodal\\<id>.md``；
  直聊台（chat_hub.py）和编排器（orchestrator.py）都调用本模块。
"""
from __future__ import annotations

import base64
import json
import re
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
TEAM_ROOT = HERE
PROJECT_ROOT = HERE.parent
MEMORY_ROOT = Path(r"D:\AmikaNG\memory\team")
VOICE_DIR = Path(r"D:\AmikaNG\memory\team\voices")
MULTIMODAL_DIR = MEMORY_ROOT / "multimodal"
CHAT_DIR = MEMORY_ROOT / "chat"
ATTACH_DIR = Path(r"D:\AmikaNG\artifacts\chat")
JOURNAL = HERE / "logs" / "journal.jsonl"

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".gif", ".webp"}
TEXT_SUFFIXES = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml",
    ".xml", ".html", ".htm", ".py", ".js", ".ts", ".tsx", ".jsx", ".css", ".c", ".h",
    ".cpp", ".hpp", ".java", ".go", ".rs", ".sh", ".ps1", ".bat", ".cmd", ".log",
    ".ini", ".cfg", ".conf", ".sql", ".toml", ".env", ".rst", ".tex",
}
AUDIO_SUFFIXES = {".wav", ".mp3", ".m4a", ".ogg", ".flac"}
FILE_KINDS = ["文本/代码", "CSV/表格", "JSON", "PDF", "Word", "Excel", "PPT", "图片", "音频", "ZIP 压缩包", "二进制"]
MAX_FILE_BYTES = 12 * 1024 * 1024
FILE_ROOTS = [
    Path(r"D:\AmikaNG"),
    Path(r"C:\Users\Terry\DoubaoWork\AmikaTest"),
    Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG"),
]
IMAGE_ROOTS = [
    Path(r"D:\AmikaNG"),
    Path(r"C:\Users\Terry\DoubaoWork\AmikaTest"),
    Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG"),
]
MAX_IMAGE_BYTES = 30 * 1024 * 1024


def _journal(event: str, **kw) -> None:
    try:
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event}
        rec.update(kw)
        with JOURNAL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def roster() -> list[dict]:
    """读取团队花名册（按文件顺序，保持 29 人）。"""
    raw = json.loads((TEAM_ROOT / "roster.json").read_text(encoding="utf-8"))
    members = raw.get("members") if isinstance(raw, dict) else raw
    return list(members or [])


def member_ids() -> list[str]:
    return [str(m.get("id")) for m in roster() if m.get("id")]


# ---------------------------------------------------------------- 语音
def ensure_profiles() -> dict:
    """为 29 人全部生成/刷新固定嗓音卡，返回统计。"""
    import voice as V

    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    profiles = {}
    for mid in member_ids():
        profiles[mid] = V.profile(mid)
    uniq = {json.dumps({k: p.get(k) for k in ("base", "semi", "formant_dev", "tilt", "rate")},
                       sort_keys=True, ensure_ascii=False) for p in profiles.values()}
    stats = {"members": len(profiles), "voice_files": len(list(VOICE_DIR.glob("*.json"))),
             "unique_voices": len(uniq)}
    _journal("multimodal_voices", **stats)
    return stats


def voice_card(mid: str) -> dict:
    import voice as V

    p = V.profile(mid)
    return {
        "base": p.get("base", ""),
        "gender": p.get("gender", ""),
        "semi": p.get("semi", 0.0),
        "formant_dev": p.get("formant_dev", 1.0),
        "tilt": p.get("tilt", 0.0),
        "rate": p.get("rate", 0),
        "volume": p.get("volume", 90),
        "card": str(V.VOICE_DIR / f"{mid}.json"),
    }


def speak(mid: str, text: str, lang: str | None = None, play: bool = False) -> Path:
    """用成员自己的嗓子合成语音；默认只落 wav 不占扬声器。"""
    import academic as A
    import lang as L
    import voice as V

    body = (text or "").strip()
    if not body:
        raise ValueError("没有要朗读的内容")
    code = (lang or L.detect(body)).lower()
    if code == "zh":
        body = A.read_aloud(body)
    p = V.synth(mid, body[:500], lang=code)
    if play:
        V.play(p)
    return p


def listen(path: Path | str, lang: str = "auto") -> str:
    """离线转写一段语音（wav）。失败时抛出明确原因，不静默吞掉。"""
    import voice as V

    p = Path(path)
    if not p.exists():
        raise FileNotFoundError(f"音频不存在：{p}")
    return V.transcribe(p, lang)


# ---------------------------------------------------------------- 文件解析（老板直聊台上传的任意文件）
def _decode_text(raw: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16", "latin-1"):
        try:
            return raw.decode(enc)
        except Exception:  # noqa: BLE001
            continue
    return raw.decode("utf-8", errors="replace")


def _one_line(text: str, limit: int = 160) -> str:
    return re.sub(r"\s+", " ", text or "").strip()[:limit]


def _trim_body(text: str, max_chars: int) -> tuple[str, bool]:
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars] + f"\n…（正文共 {len(text)} 字，已截断，只保留前 {max_chars} 字）", True


def _extract_pdf(p: Path, max_chars: int) -> tuple[str, str, dict]:
    text = ""
    pages = 0
    notes = []
    try:
        from pypdf import PdfReader
        r = PdfReader(str(p))
        pages = len(r.pages)
        parts = []
        for page in r.pages[:80]:
            try:
                parts.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001
                continue
        text = "\n".join(x for x in parts if x.strip())
    except Exception as exc:  # noqa: BLE001
        notes.append(f"pypdf 失败：{type(exc).__name__}: {exc}")
    if len(text.strip()) < 40:
        try:
            try:
                import pymupdf as fitz  # PyMuPDF 新导入名
            except ImportError:
                import fitz
            doc = fitz.open(str(p))
            pages = pages or len(doc)
            parts = []
            for i, page in enumerate(doc):
                if i >= 80:
                    break
                parts.append(page.get_text() or "")
            ft = "\n".join(x for x in parts if x.strip())
            if len(ft) > len(text):
                text = ft
            # 扫描件没有文字层：前 3 页渲染成图走本机 OCR 兜底
            if len(text.strip()) < 40 and pages:
                ocr_parts = []
                try:
                    import screen as S
                    import tempfile
                    for i in range(min(3, pages)):
                        pix = doc[i].get_pixmap(dpi=150)
                        tmp = Path(tempfile.gettempdir()) / f"amika_pdf_{int(time.time()*1000)}_{i}.png"
                        pix.save(str(tmp))
                        try:
                            ocr_parts.append(S.ocr(tmp))
                        except Exception as exc:  # noqa: BLE001
                            notes.append(f"扫描页 OCR 失败：{type(exc).__name__}: {exc}")
                        finally:
                            try:
                                tmp.unlink()
                            except OSError:
                                pass
                    if any(x.strip() for x in ocr_parts):
                        text = "\n".join(ocr_parts)
                        notes.append("PDF 无文字层，已用本机 OCR 识别前 3 页")
                except Exception as exc:  # noqa: BLE001
                    notes.append(f"扫描件 OCR 未执行：{type(exc).__name__}: {exc}")
        except Exception as exc:  # noqa: BLE001
            notes.append(f"PyMuPDF 失败：{type(exc).__name__}: {exc}")
    body, cut = _trim_body(text, max_chars)
    meta = {"pages": pages, "notes": notes, "truncated": cut}
    if not body.strip():
        return "", "PDF", meta
    return body, f"PDF · {pages} 页 · 提取 {len(text)} 字", meta


def _extract_docx(p: Path, max_chars: int) -> tuple[str, str, dict]:
    try:
        import docx
        d = docx.Document(str(p))
        parts = [par.text for par in d.paragraphs if par.text and par.text.strip()]
        for tbl in d.tables:
            for row in tbl.rows:
                cells = [c.text.strip() for c in row.cells]
                if any(cells):
                    parts.append("\t".join(cells))
        text = "\n".join(parts)
        return _trim_body(text, max_chars)[0], f"Word 文档 · {len(d.paragraphs)} 段 / {len(d.tables)} 表", {"truncated": len(text) > max_chars}
    except Exception as exc:  # noqa: BLE001
        return "", "Word 文档", {"error": f"{type(exc).__name__}: {exc}"}


def _extract_xlsx(p: Path, max_chars: int) -> tuple[str, str, dict]:
    try:
        import openpyxl
        wb = openpyxl.load_workbook(str(p), read_only=True, data_only=True)
        parts, sheets = [], []
        for ws in wb.worksheets:
            sheets.append(ws.title)
            lines = [f"### 工作表：{ws.title}"]
            n = 0
            for row in ws.iter_rows(values_only=True):
                vals = ["" if v is None else str(v) for v in row[:30]]
                if not any(v.strip() for v in vals):
                    continue
                lines.append("\t".join(vals).rstrip())
                n += 1
                if n >= 200 or sum(len(x) for x in lines) > max_chars * 2:
                    lines.append("…（该表行数过多，已截断）")
                    break
            parts.append("\n".join(lines))
        try:
            wb.close()
        except Exception:  # noqa: BLE001
            pass
        text = "\n\n".join(parts)
        return _trim_body(text, max_chars)[0], f"Excel · {len(sheets)} 个工作表（{'、'.join(sheets[:6])}）", {"sheets": sheets, "truncated": len(text) > max_chars}
    except Exception as exc:  # noqa: BLE001
        return "", "Excel", {"error": f"{type(exc).__name__}: {exc}"}


def _extract_pptx(p: Path, max_chars: int) -> tuple[str, str, dict]:
    try:
        from pptx import Presentation
        prs = Presentation(str(p))
        parts = []
        for i, slide in enumerate(prs.slides, 1):
            lines = []
            for sh in slide.shapes:
                if getattr(sh, "has_text_frame", False) and sh.text_frame:
                    t = sh.text_frame.text
                    if t and t.strip():
                        lines.append(t.strip())
                if getattr(sh, "has_table", False) and sh.table:
                    for row in sh.table.rows:
                        cells = [c.text.strip() for c in row.cells]
                        if any(cells):
                            lines.append("\t".join(cells))
            if lines:
                parts.append(f"### 第 {i} 页\n" + "\n".join(lines))
        text = "\n\n".join(parts)
        return _trim_body(text, max_chars)[0], f"PPT · {len(prs.slides)} 页", {"slides": len(prs.slides), "truncated": len(text) > max_chars}
    except Exception as exc:  # noqa: BLE001
        return "", "PPT", {"error": f"{type(exc).__name__}: {exc}"}


def _extract_csv(p: Path, max_chars: int) -> tuple[str, str, dict]:
    import csv
    import io
    raw = p.read_bytes()
    text0 = _decode_text(raw[:2_000_000])
    delim = "\t" if p.suffix.lower() == ".tsv" else ","
    try:
        rows = list(csv.reader(io.StringIO(text0), delimiter=delim))
    except Exception:  # noqa: BLE001
        rows = [line.split(delim) for line in text0.splitlines()]
    rows = [r for r in rows if any(str(x).strip() for x in r)]
    if not rows:
        return "", "CSV 表格 · 空表", {"rows": 0}
    cols = max(len(r) for r in rows)
    head = "\n".join("\t".join(str(c) for c in r) for r in rows[:60])
    text = f"表头/前几行：\n{head}\n（共 {len(rows)} 行 × {cols} 列）"
    body, _ = _trim_body(text, max_chars)
    return body, f"CSV 表格 · {len(rows)} 行 × {cols} 列", {"rows": len(rows), "cols": cols}


def _extract_zip(p: Path) -> tuple[str, str, dict]:
    import zipfile
    try:
        zf = zipfile.ZipFile(str(p))
        infos = zf.infolist()
        names = []
        for info in infos[:80]:
            names.append(f"{info.filename}（{info.file_size} 字节）")
        zf.close()
        text = "压缩包内文件：\n" + "\n".join(names) + (f"\n…共 {len(infos)} 个条目" if len(infos) > 80 else "")
        return text[:6000], f"ZIP 压缩包 · {len(infos)} 个条目（只列清单，不解压）", {"entries": len(infos)}
    except Exception as exc:  # noqa: BLE001
        return "", "ZIP 压缩包", {"error": f"{type(exc).__name__}: {exc}"}


def _extract_audio(p: Path) -> tuple[str, str, dict]:
    if p.suffix.lower() != ".wav":
        return "", "音频", {"error": "目前只对 .wav 做离线转写；mp3/m4a/ogg/flac 请转成 wav 或直接用浏览器录音按钮"}
    try:
        text = listen(p, "auto").strip()
        if not text:
            return "", "音频 · 未识别到语音", {"chars": 0}
        return f"音频转写：\n{text}", f"音频 · 离线转写 {len(text)} 字", {"chars": len(text)}
    except Exception as exc:  # noqa: BLE001
        return "", "音频", {"error": f"{type(exc).__name__}: {exc}"}


def extract_file(path: Path | str, max_chars: int = 8000) -> dict:
    """本机解析直聊台上传的文件，返回可直接给成员看的摘要与正文。

    覆盖：文本/代码、CSV/TSV、JSON、PDF（含前 3 页 OCR 兜底）、DOCX、XLSX、PPTX、
    图片（复用本地视觉层）、WAV（离线转写）、ZIP（只列清单）。二进制/损坏/加密文件
    只返回元信息与真实错误，不编造正文。
    """
    import hashlib

    p = Path(path)
    if not p.exists() or not p.is_file():
        return {"ok": False, "name": p.name, "kind": "未知", "size": 0, "path": str(p),
                "summary": "文件不存在", "detail": "", "error": "文件不存在"}
    raw_head = p.read_bytes()[:4096]
    size = p.stat().st_size
    ext = p.suffix.lower()
    sha = hashlib.sha256(p.read_bytes()).hexdigest()[:16] if size <= MAX_FILE_BYTES else ""
    meta: dict = {"size": size, "ext": ext, "sha256_16": sha, "truncated": False}
    name = p.name
    kind = "二进制"
    text = ""
    summary = ""
    error = ""

    try:
        if ext in IMAGE_SUFFIXES:
            kind = "图片"
            info = _analyze_image(p)
            if info.get("ok"):
                text = format_image(info, "老板上传的图片文件")
                summary = image_summary(info)
            else:
                error = str(info.get("error") or info.get("vision_error") or "识图失败")
                text = f"[识图失败] {error}"
                summary = "识图失败：" + error
        elif ext in AUDIO_SUFFIXES:
            text, audio_summary, more = _extract_audio(p)
            kind = "音频"
            meta.update(more or {})
            if meta.get("error"):
                error = meta["error"]
                summary = "音频解析失败：" + error
            elif text:
                summary = audio_summary
            else:
                summary = "音频：未识别到文字"
                error = "音频里没有识别到语音"
        elif ext == ".pdf":
            text, summary, more = _extract_pdf(p, max_chars)
            kind = "PDF"
            meta.update(more or {})
            if not text:
                error = "PDF 没有可提取的文字（可能是扫描件/加密/损坏）"
        elif ext == ".docx":
            text, summary, more = _extract_docx(p, max_chars)
            kind = "Word"
            meta.update(more or {})
            if meta.get("error"):
                error = meta["error"]
        elif ext in (".xlsx", ".xlsm"):
            text, summary, more = _extract_xlsx(p, max_chars)
            kind = "Excel"
            meta.update(more or {})
            if meta.get("error"):
                error = meta["error"]
        elif ext == ".pptx":
            text, summary, more = _extract_pptx(p, max_chars)
            kind = "PPT"
            meta.update(more or {})
            if meta.get("error"):
                error = meta["error"]
        elif ext in (".csv", ".tsv"):
            kind = "CSV/表格"
            text, summary, more = _extract_csv(p, max_chars)
            meta.update(more or {})
        elif ext == ".zip":
            kind = "ZIP 压缩包"
            text, summary, more = _extract_zip(p)
            meta.update(more or {})
            if meta.get("error"):
                error = meta["error"]
        elif ext == ".json" or ext == ".jsonl":
            kind = "JSON"
            body = _decode_text(p.read_bytes()[:2_000_000])
            try:
                obj = json.loads(body)
                if isinstance(obj, dict):
                    summary = f"JSON 对象 · {len(obj)} 个顶层键（{', '.join(list(obj.keys())[:6])}）"
                elif isinstance(obj, list):
                    summary = f"JSON 数组 · {len(obj)} 项"
                else:
                    summary = f"JSON 标量 · {type(obj).__name__}"
            except Exception:  # noqa: BLE001
                summary = f"JSON（解析失败，按文本处理）· {len(body.splitlines())} 行"
            text = body
            body_trim, cut = _trim_body(text, max_chars)
            text = body_trim
            meta["truncated"] = cut
        elif ext in TEXT_SUFFIXES or (not ext and b"\x00" not in raw_head):
            kind = "文本/代码"
            raw = p.read_bytes()
            if b"\x00" in raw_head[:1024] and ext not in (".utf-16",):
                # 看起来是二进制却挂了文本扩展名：仅给元信息
                kind = "二进制"
                error = "文件含二进制内容，未按文本解析"
                summary = f"二进制文件 · {size} 字节"
            else:
                data = raw[:3_000_000]
                text0 = _decode_text(data)
                lines = text0.splitlines()
                body_trim, cut = _trim_body(text0, max_chars)
                text = body_trim
                meta["truncated"] = cut or len(raw) > len(data)
                summary = f"文本 · {len(lines)} 行 · {len(raw)} 字节"
        else:
            kind = "二进制"
            # 无扩展名/未知后缀：试一下是否是纯文本
            if b"\x00" not in raw_head:
                try:
                    probe = raw_head.decode("utf-8")
                    if sum(ch.isprintable() or ch in "\r\n\t" for ch in probe) / max(1, len(probe)) > 0.92:
                        kind = "文本/代码"
                        text0 = _decode_text(p.read_bytes()[:3_000_000])
                        body_trim, cut = _trim_body(text0, max_chars)
                        text = body_trim
                        meta["truncated"] = cut
                        summary = f"文本 · {len(text0.splitlines())} 行 · {size} 字节"
                    else:
                        summary = f"二进制文件 · {size} 字节 · 无法直接读取正文"
                        error = "不支持的二进制格式（可下载查看）"
                except Exception:  # noqa: BLE001
                    summary = f"二进制文件 · {size} 字节 · 无法直接读取正文"
                    error = "不支持的二进制格式（可下载查看）"
            else:
                summary = f"二进制文件 · {size} 字节 · 无法直接读取正文"
                error = "不支持的二进制格式（可下载查看）"
    except Exception as exc:  # noqa: BLE001
        error = f"{type(exc).__name__}: {exc}"
        summary = summary or f"解析失败：{error}"
        text = text or f"[文件解析失败] {name}: {error}"

    ok = not bool(error) or bool(text.strip())
    if not summary:
        summary = f"{kind} · {size} 字节"
    detail_lines = [f"[文件] {name} · {kind} · {size} 字节"]
    if summary:
        detail_lines.append(f"摘要：{summary}")
    if error:
        detail_lines.append(f"解析状态：{error}")
    body, cut = _trim_body(text, max_chars)
    if body:
        detail_lines.append("解析正文：\n" + body)
    detail = "\n".join(detail_lines)
    res = {
        "ok": ok,
        "name": name,
        "kind": kind,
        "size": size,
        "path": str(p),
        "summary": summary,
        "detail": detail,
        "chars": len(text or ""),
        "error": error or None,
        "meta": meta,
    }
    _journal("file_extract", name=name, kind=kind, size=size, chars=len(text or ""), ok=ok)
    return res


def format_file(meta: dict) -> str:
    """单个上传文件的摘要行（UI/历史用）。"""
    name = str(meta.get("name") or "")
    kind = str(meta.get("kind") or "文件")
    summary = str(meta.get("summary") or "")
    size = int(meta.get("size") or 0)
    kb = f"{size/1024:.0f} KB" if size < 1024 * 1024 else f"{size/1024/1024:.1f} MB"
    return f"📄 {name}（{kind} · {kb}）" + (f"：{summary}" if summary else "")


def _allowed_file(path: Path) -> bool:
    try:
        rp = path.resolve()
    except Exception:  # noqa: BLE001
        return False
    if not rp.is_file() or rp.stat().st_size > MAX_FILE_BYTES:
        return False
    low = str(rp).lower()
    return any(low.startswith(str(Path(r).resolve()).lower()) for r in FILE_ROOTS)


# ---------------------------------------------------------------- 视觉
def _allowed_image(path: Path) -> bool:
    try:
        rp = path.resolve()
    except Exception:  # noqa: BLE001
        return False
    if rp.suffix.lower() not in IMAGE_SUFFIXES or not rp.is_file():
        return False
    if rp.stat().st_size > MAX_IMAGE_BYTES:
        return False
    low = str(rp).lower()
    return any(low.startswith(str(Path(r).resolve()).lower()) for r in IMAGE_ROOTS)


def _dominant_colors(rgb: np.ndarray, k: int = 4) -> list[tuple[str, float]]:
    import cv2

    small = cv2.resize(rgb, (64, 64), interpolation=cv2.INTER_AREA)
    data = small.reshape(-1, 3).astype(np.float32)
    k = max(1, min(int(k), len(data)))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 15, 1.0)
    _, labels, centers = cv2.kmeans(data, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    order = np.argsort(-counts)
    out = []
    for i in order:
        r, g, b = (int(max(0, min(255, round(float(x))))) for x in centers[i])
        out.append((f"#{r:02x}{g:02x}{b:02x}", round(float(counts[i]) / max(1, len(labels)), 3)))
    return out


def _detect_faces(rgb: np.ndarray) -> list[dict]:
    try:
        import cv2

        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if not cascade_path.exists():
            return []
        clf = cv2.CascadeClassifier(str(cascade_path))
        if clf.empty():
            return []
        boxes = clf.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=5, minSize=(40, 40))
        return [{"x": int(x), "y": int(y), "w": int(w), "h": int(h)} for x, y, w, h in boxes]
    except Exception:  # noqa: BLE001
        return []


def _detect_qr(rgb: np.ndarray) -> list[str]:
    try:
        import cv2

        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        det = cv2.QRCodeDetector()
        val, pts, _ = det.detectAndDecode(bgr)
        if val:
            return [val]
        # 小图放大一次再试
        h, w = bgr.shape[:2]
        if max(h, w) < 900:
            up = cv2.resize(bgr, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC)
            val2, _, _ = det.detectAndDecode(up)
            if val2:
                return [val2]
    except Exception:  # noqa: BLE001
        pass
    return []


def _analyze_image(path: Path, ocr_text: str | None = None) -> dict:
    """真实可验证的本地图像理解：OCR + 结构/颜色/清晰度/人脸/二维码。"""
    info: dict = {"path": str(path), "name": path.name, "ok": False}
    try:
        from PIL import Image, ImageOps

        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            w, h = im.size
            mode = im.mode
            fmt = im.format or path.suffix.lstrip(".").upper()
            rgb_im = im.convert("RGB")
            rgb = np.asarray(rgb_im, dtype=np.uint8)
        info.update(width=int(w), height=int(h), mode=mode, fmt=fmt)
    except Exception as exc:  # noqa: BLE001
        info["error"] = f"图像解码失败：{type(exc).__name__}: {exc}"
        return info

    try:
        import cv2

        gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
        brightness = float(gray.mean())
        contrast = float(gray.std())
        sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
        hsv = cv2.cvtColor(rgb, cv2.COLOR_RGB2HSV)
        saturation = float(hsv[..., 1].mean())
        colors = _dominant_colors(rgb)
        faces = _detect_faces(rgb)
        qrs = _detect_qr(rgb)
    except Exception as exc:  # noqa: BLE001
        info["vision_error"] = f"{type(exc).__name__}: {exc}"
        brightness = contrast = sharpness = saturation = 0.0
        colors, faces, qrs = [], [], []

    if ocr_text is None:
        try:
            import screen as S

            ocr_text = S.ocr(path, "auto")
        except Exception as exc:  # noqa: BLE001
            ocr_text = ""
            info["ocr_error"] = f"{type(exc).__name__}: {exc}"
    ocr_text = (ocr_text or "").strip()
    lines = [ln for ln in ocr_text.splitlines() if ln.strip()]
    chars = len(ocr_text)
    top_ratio = colors[0][1] if colors else 0.0
    if qrs:
        kind = "含二维码的图像"
    elif faces and chars < 20:
        kind = f"人物/含人脸画面（{len(faces)} 张脸）"
    elif chars >= 80 and top_ratio >= 0.30:
        kind = "界面/文档截图"
    elif chars >= 20:
        kind = "含文字图像"
    elif top_ratio >= 0.62 and sharpness < 60:
        kind = "简洁图形/图标/纯色画面"
    else:
        kind = "照片或插画"

    info.update(
        ok=True,
        kind=kind,
        brightness=round(brightness, 1),
        contrast=round(contrast, 1),
        sharpness=round(sharpness, 1),
        saturation=round(saturation, 1),
        colors=colors,
        faces=faces,
        qr_codes=qrs,
        ocr_text=ocr_text,
        ocr_chars=chars,
        ocr_lines=len(lines),
    )
    return info


def image_summary(info: dict, max_chars: int = 240) -> str:
    """把图像分析压成一行结论，供 UI 和上下文用。"""
    if not info.get("ok"):
        return f"识图失败：{info.get('error') or info.get('vision_error') or '未知错误'}"
    bits = [f"{info.get('width')}×{info.get('height')}", str(info.get("kind") or "图片")]
    if info.get("ocr_chars"):
        bits.append(f"OCR {info['ocr_chars']} 字/{info.get('ocr_lines', 0)} 行")
    if info.get("faces"):
        bits.append(f"人脸 {len(info['faces'])}")
    if info.get("qr_codes"):
        bits.append(f"二维码 {len(info['qr_codes'])}")
    pal = " ".join(c for c, _ in (info.get("colors") or [])[:3])
    if pal:
        bits.append(f"主色 {pal}")
    return " · ".join(bits)[:max_chars]


def format_image(info: dict, question: str = "") -> str:
    """把图像分析 dict 格式化成给成员看的完整文本。"""
    if not info.get("ok"):
        return f"[识图失败] {info.get('error') or info.get('vision_error') or '未知错误'}"
    head = f"[识图] {info['name']}（{info['width']}×{info['height']}，{info['kind']}）"
    if question:
        head += f" 关注：{question}"
    lines = [
        head,
        f"图像指标：亮度 {info['brightness']} · 对比度 {info['contrast']} · 清晰度 {info['sharpness']} · "
        f"饱和度 {info['saturation']} · 主色 " + " ".join(f"{c}({r:.0%})" for c, r in (info.get("colors") or [])[:4]),
        f"人脸 {len(info.get('faces') or [])} · 二维码 {len(info.get('qr_codes') or [])}"
        + (f"（内容：{info['qr_codes'][0][:200]}）" if info.get("qr_codes") else ""),
    ]
    text = info.get("ocr_text") or ""
    if text:
        if len(text) > 2600:
            text = text[:2600] + f"\n…（OCR 共 {len(text)} 字，已截断）"
        lines.append(f"OCR 文字（{info['ocr_chars']} 字 / {info['ocr_lines']} 行）：\n{text}")
    else:
        lines.append("OCR 文字：未识别到文字")
    return "\n".join(lines)


def see_image(path: Path | str, question: str = "", check_roots: bool = True,
              ocr_text: str | None = None) -> str:
    """识图：返回可直接放进成员上下文的文本（结构 + OCR 正文）。"""
    p = Path(path)
    if check_roots and not _allowed_image(p):
        return f"[识图失败] 不允许读取或不是图片：{p}"
    info = _analyze_image(p, ocr_text=ocr_text)
    if info.get("ok"):
        _journal("image_look", path=str(p), kind=info.get("kind"), chars=info.get("ocr_chars", 0),
                 faces=len(info.get("faces") or []), qr=len(info.get("qr_codes") or []))
    return format_image(info, question)


def see_screen(question: str = "", lang: str = "auto") -> str:
    """截当前屏幕并做 OCR + 图像结构分析；只读，不改动桌面。"""
    import screen as S

    p = S.grab()
    try:
        text = S.ocr(p, lang)
    except Exception as exc:  # noqa: BLE001
        text = ""
        err = f"{type(exc).__name__}: {exc}"
    else:
        err = ""
    info = _analyze_image(p, ocr_text=text)
    head = f"[屏幕识图 {time.strftime('%H:%M:%S')}]" + (f" 关注：{question}" if question else "")
    body = image_summary(info)
    lines = [head, f"文件：{p}", f"图像：{body}"]
    if info.get("ok"):
        if info.get("faces"):
            lines.append(f"检测到人脸 {len(info['faces'])} 张")
        if info.get("qr_codes"):
            lines.append("二维码内容：" + "；".join(info["qr_codes"])[:300])
        text = info.get("ocr_text") or ""
        if text:
            if len(text) > 2600:
                text = text[:2600] + f"\n…（后面还有 {len(text) - 2600} 字，已截断）"
            lines.append("OCR 文字：\n" + text)
        else:
            lines.append("OCR 文字：这一屏没识别到文字" + (f"（OCR 错误：{err}）" if err else "，可能是图片或视频画面"))
    else:
        lines.append(f"[识屏失败] {info.get('error') or info.get('vision_error') or err}")
    _journal("screen_look", chars=info.get("ocr_chars", 0), question=question[:60])
    return "\n".join(lines)


# ---------------------------------------------------------------- 文本/卡片
def extract_speak(text: str) -> str:
    lines = re.findall(r"\[\[speak:([^\]\n]{1,500})\]\]", text or "")
    return " ".join(lines).strip()


def clean_reply(text: str) -> str:
    """去掉给调度器看的工具标签，保留正文。"""
    t = re.sub(r"\[\[(?:speak|screen|look|image|hear|remember|read|list|grep|test|shell|train|gh|gpu|colab|recall|calc|find|digest|fetch|search|websearch|windows|ssize|mrd|shop):[^\]\n]*\]\]", "", text or "")
    t = re.sub(r"\[\[(?:screen|windows|ssize)\]\]", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def clean_for_speech(text: str, limit: int = 420) -> str:
    t = clean_reply(text)
    t = re.sub(r"```.*?```", " ", t, flags=re.S)
    t = re.sub(r"[#*_>`~\[\]()【】《》「」]|https?://\S+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > limit:
        cut = max(t.rfind(s, 0, limit) for s in "。！？；.!?;\n")
        t = t[: cut + 1] if cut > limit * 0.5 else t[:limit] + "……"
    return t.strip()


def capability_brief(mid: str) -> str:
    """高优先级事实块：防止成员在直聊里误称自己只能看文字/还没接语音。"""
    import lang as L

    card = voice_card(mid)
    return (
        "【系统已接通的多模态事实（回答能力问题时按这个说，不要凭空否认）】\n"
        f"- 你的固定嗓音：{str(card.get('base') or '').replace('Microsoft ', '')}"
        f"（音高 {card.get('semi'):+.2f} 半音，共振峰 {card.get('formant_dev'):.3f}）；"
        "你每条回复都会被系统合成成你自己的声音。\n"
        "- 听：老板在直聊台发的语音会先经本机 vosk 离线转写成文字再交给你，所以你能听见老板的语音。\n"
        "- 看：老板发来的图片会先经本机视觉层做 OCR 文字识别 + 尺寸/界面类型/主色/人脸/二维码分析再交给你；"
        "你也能写 [[screen:找什么]] 看当前屏幕、写 [[look:图片路径|关注点]] 看本机图片。\n"
        "- 文件：老板在直聊台上传的文件会先经本机解析成文字再交给你，支持 PDF / Word / Excel / PPT / CSV / JSON / "
        "文本与代码 / 图片 / WAV 语音 / ZIP 清单；扫描版 PDF 会尝试前 3 页 OCR。\n"
        "- 限制：本地视觉没有通用物体识别大模型，不要声称能识别任意物体；识别不到的文字/内容就直说没识别到；"
        "加密、损坏或不支持的二进制文件只能拿到文件名/大小等元信息，不要编造文件内容。\n"
        f"- 语言：支持 {len(L.LANGS)} 种语言，老板用哪种语言你就用哪种语言回答。\n"
        "- 因此不要说「目前只能接收文字信息」「尚未验证实时语音接收能力」「无法看到图片」「不能读文件」这类旧说法。"
    )


def chat_system_block(mid: str) -> str:
    """直聊台注入的系统补充：告诉成员这是老板本人对话 + 自己的多模态能力。"""
    card = voice_card(mid)
    base = str(card.get("base") or "Windows SAPI").replace("Microsoft ", "")
    return (
        "【直接对话模式 · 老板本人在浏览器直聊台和你说话】\n"
        "- 像你本人一样自然回应，先接住老板的话，不要写成工作任务报告，也不要编造没看到的东西。\n"
        "- 这是持续会话：下面会附最近对话，你要接得上；不知道就直说不知道。\n"
        f"- 你的声音固定为 {base}（音高 {card.get('semi'):+.2f} 半音，共振峰 {card.get('formant_dev'):.3f}），"
        "直聊台会自动用你的嗓子朗读回复；你不需要写 [[speak:]] 也能被老板听见。\n"
        "- 老板发来的图片已由本地视觉层处理并附在消息里；老板上传的文件（PDF/Word/Excel/PPT/代码/文本/表格等）"
        "已由本机解析出文字附在消息里；你也可以写 [[screen:找什么]] 看当前屏幕，或写 [[look:图片路径|关注点]] 看本机图片。\n"
        "- 老板说其他语言时，你用同一种语言回答。"
    )


def write_cards() -> dict:
    """为 29 人写多模态能力卡，并把路径回填到花名册（幂等）。"""
    import lang as L

    ensure_profiles()
    MULTIMODAL_DIR.mkdir(parents=True, exist_ok=True)
    roster_path = TEAM_ROOT / "roster.json"
    raw = json.loads(roster_path.read_text(encoding="utf-8"))
    members = raw.get("members") if isinstance(raw, dict) else raw
    langs = "、".join(v.get("name", k) for k, v in L.LANGS.items())
    written = 0
    for m in members:
        mid = str(m.get("id"))
        vc = voice_card(mid)
        card_path = MULTIMODAL_DIR / f"{mid}.md"
        body = f"""# {m.get('name', mid)} · 多模态能力卡

- 岗位：{m.get('post', '')}
- 嗓音：{str(vc.get('base', '')).replace('Microsoft ', '')}（音高 {vc.get('semi'):+.2f} 半音，共振峰 {vc.get('formant_dev'):.3f}，倾斜 {vc.get('tilt'):+.2f}，语速 {vc.get('rate'):+d}）
- 语音输出：`multimodal.speak("{mid}", text)` → `D:\\AmikaNG\\artifacts\\voice\\outbox\\`
- 语音输入：`multimodal.listen(wav)`，本机 vosk 离线模型（zh/en/ru/de/es/fr/ja/ko），不外发
- 视觉输入：`multimodal.see_image(path, question)` / `multimodal.see_screen(question)`
  - Windows OCR 多语种文字识别
  - 图像尺寸、截图/人物/含文字类型判断、主色、亮度/对比度/清晰度
  - OpenCV Haar 人脸检测、二维码解码
  - 说明：不含通用物体识别大模型；拿不到的信息明确说拿不到
- 语言：{langs}（共 {len(L.LANGS)} 种）
- 文件输入：`chat_hub.py` 上传文件 → `multimodal.extract_file(path)` 本机解析
  - 文本/代码、CSV/TSV、JSON/JSONL、PDF（含扫描件前 3 页 OCR 兜底）、DOCX、XLSX、PPTX、图片、WAV 语音、ZIP 清单
  - 加密/损坏/不支持的二进制只返回元信息，不编造正文
- 直聊入口：`chat_hub.py`（浏览器）与 `voice_console.py`（命令行语音台）；每次对话记入 `D:\\AmikaNG\\memory\\team\\chat\\{mid}.jsonl`
- 独立工作：接收 `orchestrator.py` 派单，按 `role_skills.py` 的岗位技能独立完成并落盘验收
"""
        card_path.write_text(body, encoding="utf-8")
        m["voice_card"] = str(VOICE_DIR / f"{mid}.json")
        m["multimodal_card"] = str(card_path)
        m["multimodal"] = {
            "voice_out": True, "voice_in": True, "vision_ocr": True,
            "vision_structure": True, "vision_faces": True, "vision_qr": True,
            "file_input": True, "file_kinds": FILE_KINDS,
            "languages": len(L.LANGS), "direct_chat": True,
        }
        written += 1
    roster_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    _journal("multimodal_cards", written=written)
    return {"cards": written, "dir": str(MULTIMODAL_DIR)}


def status() -> dict:
    """多模态能力体检（真实文件/依赖计数，不虚报）。"""
    import lang as L
    import voice as V

    try:
        import screen as S

        ocr_langs = S.langs()
    except Exception:  # noqa: BLE001
        ocr_langs = []
    try:
        import PIL  # type: ignore  # noqa: F401

        has_pil = True
    except Exception:  # noqa: BLE001
        has_pil = False
    try:
        import cv2  # type: ignore  # noqa: F401

        has_cv2 = True
    except Exception:  # noqa: BLE001
        has_cv2 = False
    profiles = [voice_card(mid) for mid in member_ids()]
    uniq = {json.dumps({k: p.get(k) for k in ("base", "semi", "formant_dev", "tilt", "rate")},
                       sort_keys=True, ensure_ascii=False) for p in profiles}
    return {
        "members": len(profiles),
        "voice_files": len(list(VOICE_DIR.glob("*.json"))),
        "unique_voices": len(uniq),
        "audio_models": sorted(p.name.replace("vosk-", "") for p in V.MODELS.glob("vosk-*")),
        "languages": len(L.LANGS),
        "ocr_langs": ocr_langs,
        "vision": {"ocr": bool(ocr_langs), "pil": has_pil, "cv2": has_cv2,
                   "faces": has_cv2, "qr": has_cv2,
                   "semantic_model": False},
        "file_input": True,
        "file_kinds": FILE_KINDS,
        "chat_dir": str(CHAT_DIR),
        "cards": len(list(MULTIMODAL_DIR.glob("*.md"))) if MULTIMODAL_DIR.exists() else 0,
    }


if __name__ == "__main__":
    import sys

    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"
    if cmd == "init":
        print(json.dumps({"voices": ensure_profiles(), "cards": write_cards()}, ensure_ascii=False, indent=2))
    elif cmd == "status":
        print(json.dumps(status(), ensure_ascii=False, indent=2))
    elif cmd == "see" and len(sys.argv) > 2:
        print(see_image(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""))
    elif cmd == "screen":
        print(see_screen(sys.argv[2] if len(sys.argv) > 2 else ""))
    else:
        print("用法: python multimodal.py init|status|see <图片> [问题]|screen [问题]")