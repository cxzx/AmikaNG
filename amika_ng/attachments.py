"""文件上传（0.14.0）：把本地文件 / 目录 / 网络直链 / data URL 收进 AmikaNG 并可注入对话。

支持类型：
  * 图片  png/jpg/jpeg/webp/bmp/gif/tif/tiff/svg（记录尺寸/大小/预览）
  * 文档  txt/md/markdown/rst/csv/tsv/json/jsonl/py/js/ts/html/pdf/docx/epub/pptx/xlsx（提取正文供长文/问答使用）
  * 音频  wav/mp3/m4a/ogg/flac（可接入 ASR 转写钩子 transcribe）
  * 视频  mp4/mkv/mov/avi/webm（记录元信息；暂不做画面解析）
  * 其它任意二进制文件也原样保存（kind=other）

来源：
  * 本地文件路径 / 目录（批量）
  * http(s) 直链（如 GitHub raw、对象存储、网盘生成的直链、Google Drive 文件链接）
  * data: 内联数据 URL
  * 云盘分享页面（百度网盘 / 夸克 / 阿里云盘 / 115 / 123云盘 / OneDrive / 飞书云盘等）：
      **不自动抓取**（需要登录/提取码/人机验证，且平台条款通常禁止自动化下载）；会明确提示用户
      在网盘中「下载/导出」或生成直链后再上传。

所有文件复制进附件库（默认 data/attachments，经 storage.resolve_dir 磁盘守卫：目标盘空间不足自动换盘），
索引保存在 index.json，提取出的正文保存为 texts/<id>.txt。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable, Optional

from . import longdoc as ld
from . import storage

DEFAULT_ATTACHMENTS_CONFIG = {
    "enabled": True,
    "store_dir": "data/attachments",
    "max_file_mb": 200,
    "max_download_mb": 300,
    "max_text_chars": 6000,
    "max_store_text_chars": 2000000,
    "max_files_kept": 500,
    "allow_network": True,
    "timeout_s": 30,
    "user_agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AmikaNG-Attachments/1.0",
}

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".tif", ".tiff", ".svg"}
DOC_EXT = {".txt", ".md", ".markdown", ".rst", ".log", ".csv", ".tsv", ".json", ".jsonl", ".py", ".js", ".ts",
           ".html", ".htm", ".xhtml", ".xml", ".yaml", ".yml", ".ini", ".toml", ".pdf", ".docx", ".epub",
           ".pptx", ".xlsx"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma"}
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".wmv"}
ARCHIVE_EXT = {".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"}

_MIME_BY_EXT = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
    ".bmp": "image/bmp", ".svg": "image/svg+xml", ".pdf": "application/pdf", ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".epub": "application/epub+zip", ".txt": "text/plain", ".md": "text/markdown", ".csv": "text/csv",
    ".json": "application/json", ".jsonl": "application/x-ndjson", ".html": "text/html", ".htm": "text/html",
    ".mp3": "audio/mpeg", ".wav": "audio/wav", ".m4a": "audio/mp4", ".ogg": "audio/ogg", ".flac": "audio/flac",
    ".mp4": "video/mp4", ".mkv": "video/x-matroska", ".mov": "video/quicktime", ".webm": "video/webm",
    ".zip": "application/zip", ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
}

# 云盘分享页面主机（需要登录/提取码/人机验证，无法也不应自动抓取）
CLOUD_HOSTS: dict[str, str] = {
    "pan.baidu.com": "百度网盘", "yun.baidu.com": "百度网盘", "eyun.baidu.com": "百度企业网盘",
    "pan.quark.cn": "夸克网盘", "drive.quark.cn": "夸克网盘",
    "aliyundrive.com": "阿里云盘", "www.aliyundrive.com": "阿里云盘", "www.alipan.com": "阿里云盘", "alipan.com": "阿里云盘",
    "115.com": "115网盘", "115cdn.com": "115网盘", "123pan.com": "123云盘", "www.123pan.com": "123云盘",
    "lanzou.com": "蓝奏云", "lanzoux.com": "蓝奏云", "lanzoui.com": "蓝奏云", "lanzouw.com": "蓝奏云",
    "caiyun.139.com": "移动云盘", "yun.139.com": "移动云盘", "weiyun.com": "腾讯微云",
    "1drv.ms": "OneDrive", "onedrive.live.com": "OneDrive", "sharepoint.com": "OneDrive/SharePoint",
    "pan.baidu.com.cn": "百度网盘",
}

_LOCK = threading.RLock()


class AttachmentError(ValueError):
    """上传/解析错误。"""


def attachments_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_ATTACHMENTS_CONFIG)
    cfg.update((config or {}).get("attachments") or {})
    return cfg


def _resolve_store_root(config: Optional[dict]) -> Path:
    from .config import resolve_config_path
    cfg = attachments_cfg(config)
    if config and config.get("_config_path"):
        p = resolve_config_path(config, cfg.get("store_dir") or "data/attachments")
    else:
        raw = Path(str(cfg.get("store_dir") or "data/attachments")).expanduser()
        p = raw if raw.is_absolute() else (Path.cwd() / raw)
    return storage.resolve_dir(config, p, purpose="attachments", create=True)


def _index_path(root: Path) -> Path:
    return root / "index.json"


def _load_index(root: Path) -> dict:
    p = _index_path(root)
    if not p.is_file():
        return {"version": 1, "items": []}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except Exception:
        pass
    return {"version": 1, "items": []}


def _save_index(root: Path, data: dict) -> None:
    p = _index_path(root)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, p)


# ---------------------------------------------------------------------------- 分类
def classify(name: str, mime: str = "") -> str:
    ext = Path(str(name or "")).suffix.lower()
    mt = str(mime or "").lower()
    if ext in IMAGE_EXT or mt.startswith("image/"):
        return "image"
    if ext in DOC_EXT or mt.startswith("text/") or mt in ("application/pdf", "application/json"):
        return "document"
    if ext in AUDIO_EXT or mt.startswith("audio/"):
        return "audio"
    if ext in VIDEO_EXT or mt.startswith("video/"):
        return "video"
    if ext in ARCHIVE_EXT or "zip" in mt or "compressed" in mt:
        return "archive"
    return "other"


def guess_mime(name: str) -> str:
    return _MIME_BY_EXT.get(Path(str(name or "")).suffix.lower(), "application/octet-stream")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _safe_name(name: str) -> str:
    base = Path(str(name or "file")).name or "file"
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base).strip() or "file"
    return base[:120]


def _image_size(path: Path) -> tuple[Optional[int], Optional[int]]:
    ext = path.suffix.lower()
    try:
        if ext == ".png":
            data = path.read_bytes()[:32]
            if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
                return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
        if ext == ".gif":
            data = path.read_bytes()[:10]
            if data[:3] == b"GIF" and len(data) >= 10:
                return int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
        if ext == ".bmp":
            data = path.read_bytes()[:26]
            if data[:2] == b"BM" and len(data) >= 26:
                return int.from_bytes(data[18:22], "little"), int.from_bytes(data[22:26], "little")
        if ext in (".jpg", ".jpeg"):
            return _jpeg_size(path)
        if ext == ".webp":
            return _webp_size(path)
        return None, None
    except Exception:
        return None, None


def _jpeg_size(path: Path) -> tuple[Optional[int], Optional[int]]:
    """纯 Python 读取 JPEG 宽高（扫描 SOF 段），不依赖 Pillow。"""
    with open(path, "rb") as fh:
        data = fh.read(1 << 20)
    if data[:2] != b"\xff\xd8":
        return None, None
    i, n = 2, len(data)
    while i + 9 < n:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        if marker == 0xD9 or marker == 0xDA:
            break
        seg_len = int.from_bytes(data[i + 2:i + 4], "big")
        if seg_len < 2:
            break
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h = int.from_bytes(data[i + 5:i + 7], "big")
            w = int.from_bytes(data[i + 7:i + 9], "big")
            return (w, h) if w and h else (None, None)
        i += 2 + seg_len
    return None, None


def _webp_size(path: Path) -> tuple[Optional[int], Optional[int]]:
    """纯 Python 读取 WebP 宽高（VP8 / VP8L / VP8X），不依赖 Pillow。"""
    data = path.read_bytes()[:64]
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None, None
    chunk = data[12:16]
    p = data[20:]
    if chunk == b"VP8X" and len(p) >= 10:
        w = 1 + int.from_bytes(p[4:7], "little")
        h = 1 + int.from_bytes(p[7:10], "little")
        return w, h
    if chunk == b"VP8 " and len(p) >= 10:
        w = int.from_bytes(p[6:8], "little") & 0x3FFF
        h = int.from_bytes(p[8:10], "little") & 0x3FFF
        return (w, h) if w and h else (None, None)
    if chunk == b"VP8L" and len(p) >= 5:
        bits = int.from_bytes(p[1:5], "little")
        w = (bits & 0x3FFF) + 1
        h = ((bits >> 14) & 0x3FFF) + 1
        return w, h
    return None, None


def _extract_document(path: Path, max_chars: int) -> str:
    """0.29.0：DOCX/PPTX/XLSX 走自研纯标准库 OOXML 解析，不再依赖 python-pptx/openpyxl。"""
    ext = path.suffix.lower()
    if ext in (".docx", ".pptx", ".xlsx"):
        try:
            from .nativeio import extract_document
            return extract_document(path)[:max_chars]
        except Exception as exc:
            raise AttachmentError(f"{ext} 解析失败（自研 nativeio）: {type(exc).__name__}: {exc}")
    doc = ld.load_document(path)
    return str(doc.get("text") or "")[:max_chars]



# ---------------------------------------------------------------------------- 记录读写
def _find_by_id(items: list[dict], att_id: str) -> Optional[dict]:
    for it in items:
        if it.get("id") == att_id:
            return it
    return None


def list_attachments(config: Optional[dict], *, limit: int = 50, kind: Optional[str] = None) -> list[dict]:
    root = _resolve_store_root(config)
    with _LOCK:
        data = _load_index(root)
    items = data.get("items", [])
    if kind:
        items = [it for it in items if it.get("kind") == kind]
    return list(reversed(items))[: int(limit or 50)]


def get_attachment(config: Optional[dict], att_id: str) -> Optional[dict]:
    root = _resolve_store_root(config)
    with _LOCK:
        data = _load_index(root)
    return _find_by_id(data.get("items", []), str(att_id or "").strip())


def read_text(config: Optional[dict], att_id: str, *, max_chars: Optional[int] = None) -> str:
    root = _resolve_store_root(config)
    cfg = attachments_cfg(config)
    rec = get_attachment(config, att_id)
    if not rec:
        return ""
    tp = rec.get("text_path") or ""
    text = ""
    if tp and (root / tp).is_file():
        text = (root / tp).read_text(encoding="utf-8", errors="replace")
    if not text:
        text = str(rec.get("preview") or "")
    cap = int(max_chars if max_chars is not None else cfg.get("max_text_chars") or 6000)
    return text[: max(0, cap)]


def remove_attachment(config: Optional[dict], att_id: str) -> bool:
    root = _resolve_store_root(config)
    with _LOCK:
        data = _load_index(root)
        items = data.get("items", [])
        rec = _find_by_id(items, str(att_id or "").strip())
        if not rec:
            return False
        items = [it for it in items if it.get("id") != rec.get("id")]
        data["items"] = items
        _save_index(root, data)
        for rel in (rec.get("store_path"), rec.get("text_path")):
            if rel:
                try:
                    (root / rel).unlink(missing_ok=True)
                except Exception:
                    pass
    return True


def _record_ok(rec: dict) -> dict:
    rec["ok"] = True
    return rec


def _record_error(source: str, error: str, *, name: str = "") -> dict:
    return {"ok": False, "id": "", "name": name or Path(str(source)).name or str(source)[:60], "source": str(source),
            "kind": "unknown", "status": "error", "error": str(error)}


# ---------------------------------------------------------------------------- 导入
def ingest_file(config: Optional[dict], path, *, title: Optional[str] = None, note: str = "",
                origin: str = "local", origin_url: str = "", transcribe: Optional[Callable[[str], str]] = None,
                store: bool = True) -> dict:
    """导入单个本地文件：复制进附件库 + 分类 + 提取正文。返回附件记录（ok=True/False）。"""
    cfg = attachments_cfg(config)
    p = Path(path).expanduser()
    if not p.is_file():
        return _record_error(str(path), f"文件不存在: {p}")
    size = p.stat().st_size
    max_bytes = int(float(cfg.get("max_file_mb") or 200) * 1024 * 1024)
    if size > max_bytes:
        return _record_error(str(path), f"文件过大（{size / 1024 / 1024:.1f} MB > 上限 {cfg.get('max_file_mb')} MB）",
                             name=p.name)
    root = _resolve_store_root(config)
    (root / "files").mkdir(parents=True, exist_ok=True)
    (root / "texts").mkdir(parents=True, exist_ok=True)
    sha = _sha256_file(p)
    with _LOCK:
        data = _load_index(root)
        for it in data.get("items", []):
            if it.get("sha256") == sha and it.get("status") == "ok":
                dup = dict(it)
                dup["duplicate"] = True
                dup["ok"] = True
                return dup
    name = _safe_name(title or p.name)
    ext = p.suffix.lower()
    mime = guess_mime(name)
    kind = classify(name, mime)
    att_id = "att_" + sha[:12]
    rel_file = f"files/{att_id}_{name}"
    dest = root / rel_file
    try:
        shutil.copy2(p, dest)
    except Exception as exc:
        return _record_error(str(path), f"保存附件失败: {type(exc).__name__}: {exc}", name=name)

    rec: dict = {
        "id": att_id, "name": name, "title": title or p.stem, "source": str(origin_url or p.resolve()),
        "origin": origin, "kind": kind, "mime": mime, "ext": ext, "size": int(size), "sha256": sha,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"), "store_path": rel_file, "text_path": "",
        "chars": 0, "pages": 0, "width": None, "height": None, "preview": "", "status": "ok", "note": note or "",
    }
    try:
        if kind == "document":
            text = _extract_document(dest, int(cfg.get("max_store_text_chars") or 2000000))
            rec["chars"] = len(text)
            rec["pages"] = text.count("\f") + 1
            if text:
                tp = f"texts/{att_id}.txt"
                (root / tp).write_text(text, encoding="utf-8")
                rec["text_path"] = tp
                rec["preview"] = re.sub(r"\s+", " ", text[:400]).strip()
        elif kind == "image":
            w, h = _image_size(dest)
            rec["width"], rec["height"] = w, h
            dims = f"{w}×{h}, " if w and h else ""
            rec["preview"] = f"[图片] {name}（{dims}{size / 1024:.1f} KB）"
        elif kind == "audio":
            transcript = ""
            if transcribe is not None:
                try:
                    transcript = str(transcribe(str(dest)) or "").strip()
                except Exception as exc:
                    rec["note"] = (rec.get("note") or "") + f" 转写失败: {type(exc).__name__}: {exc}"
            if transcript:
                tp = f"texts/{att_id}.txt"
                (root / tp).write_text(transcript, encoding="utf-8")
                rec["text_path"] = tp
                rec["chars"] = len(transcript)
                rec["preview"] = transcript[:400]
            else:
                rec["preview"] = f"[音频] {name}（{size / 1024:.1f} KB）"
        elif kind == "video":
            rec["preview"] = f"[视频] {name}（{size / 1024 / 1024:.2f} MB，已保存，暂不做画面解析）"
        else:
            rec["preview"] = f"[{kind}] {name}（{size / 1024:.1f} KB，已保存）"
            if kind == "archive":
                rec["note"] = (rec.get("note") or "") + " 压缩包已保存，未自动解压"
    except Exception as exc:
        rec["status"] = "extracted_failed"
        msg = f"{type(exc).__name__}: {exc}"
        hint = ""
        if any(k in msg for k in ("需要", "No module", "ModuleNotFound", "not installed", "解析失败")):
            hint = "（缺少文档解析组件：运行 `amika-ng attach doctor --install` 可自动安装，之后重新上传即可提取正文）"
        rec["note"] = (rec.get("note") or "") + f" 正文提取失败: {msg}{hint}"
        rec["preview"] = f"[{kind}] {name}（{size / 1024:.1f} KB，已保存但正文提取失败）"

    if store:
        with _LOCK:
            data = _load_index(root)
            items = [it for it in data.get("items", []) if it.get("id") != att_id]
            items.append(rec)
            keep = int(cfg.get("max_files_kept") or 500)
            if len(items) > keep:
                for old in items[:-keep]:
                    for rel in (old.get("store_path"), old.get("text_path")):
                        if rel:
                            try:
                                (root / rel).unlink(missing_ok=True)
                            except Exception:
                                pass
                items = items[-keep:]
            data["items"] = items
            _save_index(root, data)
    return _record_ok(rec) if rec.get("status") == "ok" else {**rec, "ok": True, "warning": rec.get("note")}


def _filename_from_headers(url: str, headers) -> str:
    cd = ""
    try:
        cd = str(headers.get("Content-Disposition") or "")
    except Exception:
        pass
    m = re.search(r"filename\*?\s*=\s*(?:UTF-8''|utf-8''|\")?([^\";]+)", cd)
    if m:
        name = urllib.parse.unquote(m.group(1).strip().strip('"'))
        if name:
            return _safe_name(name)
    path = urllib.parse.urlparse(url).path
    name = urllib.parse.unquote(Path(path).name)
    return _safe_name(name or "download.bin")


def _google_drive_direct(url: str) -> Optional[str]:
    m = re.search(r"drive\.google\.com/(?:file/d/|open\?id=|uc\?(?:export=\w+&)?id=)([A-Za-z0-9_-]{10,})", url)
    if m:
        return f"https://drive.google.com/uc?export=download&id={m.group(1)}"
    return None


def _cloud_host(url: str) -> Optional[str]:
    try:
        host = (urllib.parse.urlparse(url).hostname or "").lower()
    except Exception:
        return None
    for key, label in CLOUD_HOSTS.items():
        if host == key or host.endswith("." + key):
            return label
    if host.endswith(".sharepoint.com"):
        return "OneDrive/SharePoint"
    return None


def ingest_url(config: Optional[dict], url: str, *, title: Optional[str] = None, note: str = "",
               transcribe: Optional[Callable[[str], str]] = None) -> dict:
    """导入网络来源：直链 / data URL / Google Drive 文件链接；云盘分享页给出明确的不支持提示。"""
    cfg = attachments_cfg(config)
    s = str(url or "").strip()
    if not s:
        return _record_error("", "链接为空")
    if s.lower().startswith("data:"):
        m = re.match(r"^data:([^;,]*)(;base64)?,(.*)$", s, re.S | re.I)
        if not m:
            return _record_error(s[:80], "data URL 格式错误")
        mime = m.group(1) or "application/octet-stream"
        raw = m.group(3)
        try:
            payload = base64.b64decode(raw) if m.group(2) else urllib.parse.unquote_to_bytes(raw)
        except Exception as exc:
            return _record_error(s[:80], f"data URL 解码失败: {exc}")
        if len(payload) > int(float(cfg.get("max_file_mb") or 200) * 1024 * 1024):
            return _record_error(s[:80], "内联数据超过大小上限")
        ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp", "image/gif": ".gif",
               "application/pdf": ".pdf", "text/plain": ".txt"}.get(mime.lower(), ".bin")
        with tempfile.TemporaryDirectory() as td:
            fp = Path(td) / f"inline{ext}"
            fp.write_bytes(payload)
            return ingest_file(config, fp, title=title or f"inline{ext}", note=note, origin="data",
                               origin_url=s[:120] + "…", transcribe=transcribe)
    if not re.match(r"^https?://", s, re.I):
        return _record_error(s, "既不是存在的本地路径，也不是 http(s) 链接")
    if not cfg.get("allow_network", True):
        return _record_error(s, "配置 attachments.allow_network=false，已禁止网络下载")
    label = _cloud_host(s)
    if label and "drive.google.com" not in s.lower():
        return _record_error(
            s, f"检测到{label}分享链接：需要登录/提取码/人机验证，且平台条款通常禁止自动化抓取。"
               f"请在网盘中下载/导出该文件（或生成可匿名访问的直链）后再上传。", name=label)
    download_url = s
    if "drive.google.com" in s.lower():
        direct = _google_drive_direct(s)
        if direct:
            download_url = direct
    max_bytes = int(float(cfg.get("max_download_mb") or 300) * 1024 * 1024)
    timeout = float(cfg.get("timeout_s") or 30)
    req = urllib.request.Request(download_url, headers={"User-Agent": str(cfg.get("user_agent") or "AmikaNG/1.0")})
    try:
        with tempfile.TemporaryDirectory() as td:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                headers = resp.headers
                ctype = str(headers.get("Content-Type") or "")
                if ctype.lower().startswith("text/html"):
                    body = resp.read(4096).decode("utf-8", errors="replace")
                    m = re.search(r"<title[^>]*>(.*?)</title>", body, re.S | re.I)
                    html_title = (m.group(1).strip() if m else "")[:60]
                    return _record_error(s, f"链接返回的是网页（{html_title or 'HTML'}）而不是文件；"
                                            f"请提供文件直链，或在对应云盘/网站下载后直接上传。", name=html_title or "网页")
                name = _filename_from_headers(download_url, headers)
                tmp = Path(td) / name
                got = 0
                with open(tmp, "wb") as fh:
                    while True:
                        chunk = resp.read(1 << 20)
                        if not chunk:
                            break
                        got += len(chunk)
                        if got > max_bytes:
                            return _record_error(s, f"下载超过上限 {cfg.get('max_download_mb')} MB")
                        fh.write(chunk)
            rec = ingest_file(config, tmp, title=title, note=note, origin="url", origin_url=s,
                              transcribe=transcribe)
            if not rec.get("title"):
                rec["title"] = Path(name).stem
            rec["name"] = name
            rec["mime"] = ctype.split(";")[0].strip() or rec.get("mime")
            return rec
    except urllib.error.HTTPError as exc:
        hint = "（Google Drive 大文件需要确认令牌或该文件未公开分享）" if "drive.google.com" in s.lower() else ""
        return _record_error(s, f"下载失败: HTTP {exc.code} {exc.reason}{hint}")
    except Exception as exc:
        return _record_error(s, f"下载失败: {type(exc).__name__}: {exc}")


def ingest_directory(config: Optional[dict], directory, *, recursive: bool = True, limit: int = 500,
                     transcribe: Optional[Callable[[str], str]] = None) -> dict:
    """批量导入目录内所有文件。"""
    rootp = Path(directory).expanduser()
    if not rootp.is_dir():
        return {"ok": False, "error": f"目录不存在: {rootp}", "items": [], "count": 0, "errors": []}
    it = rootp.rglob("*") if recursive else rootp.glob("*")
    files = sorted(f for f in it if f.is_file() and "__pycache__" not in f.parts and not f.name.startswith("."))
    files = files[: max(1, int(limit or 500))]
    items, errors = [], []
    for f in files:
        rec = ingest_file(config, f, transcribe=transcribe)
        if rec.get("ok"):
            items.append(rec)
        else:
            errors.append({"path": str(f), "error": rec.get("error")})
    return {"ok": True, "count": len(items), "failed": len(errors), "items": items, "errors": errors,
            "directory": str(rootp)}


def ingest(config: Optional[dict], source, *, title: Optional[str] = None, note: str = "",
           transcribe: Optional[Callable[[str], str]] = None) -> dict:
    """统一入口：本地文件 / 目录 / http(s) 链接 / data URL 自动分发。"""
    s = str(source or "").strip().strip('"').strip("'")
    if not s:
        return _record_error("", "来源为空")
    if s.lower().startswith("data:"):
        return ingest_url(config, s, title=title, note=note, transcribe=transcribe)
    if re.match(r"^https?://", s, re.I):
        return ingest_url(config, s, title=title, note=note, transcribe=transcribe)
    if s.lower().startswith("file://"):
        p = Path(urllib.parse.unquote(urllib.parse.urlparse(s).path.lstrip("/")) if sys_platform_win() else urllib.parse.unquote(urllib.parse.urlparse(s).path))
        return ingest(config, str(p), title=title, note=note, transcribe=transcribe)
    p = Path(s).expanduser()
    if p.is_dir():
        return ingest_directory(config, p, transcribe=transcribe)
    if p.is_file():
        return ingest_file(config, p, title=title, note=note, transcribe=transcribe)
    return _record_error(s, f"找不到文件或目录: {p}（若是云盘分享，请先下载/导出再上传）")


def sys_platform_win() -> bool:
    import sys
    return sys.platform.startswith("win")


def maybe_source(text: str) -> bool:
    """判断一段聊天文本是否本身就是单个文件路径/URL（用于自动按上传处理）。"""
    t = str(text or "").strip().strip('"')
    if not t or len(t) > 500 or any(ch in t for ch in "\n\r"):
        return False
    if re.match(r"^(https?://|data:)\S+$", t, re.I):
        return True
    if t.lower().startswith("file://"):
        return True
    try:
        p = Path(t).expanduser()
        return p.is_file() or p.is_dir()
    except Exception:
        return False


# ---------------------------------------------------------------------------- 可选解析依赖自检 / 自安装（缺什么自己装）
OPTIONAL_PARSERS: list[dict] = [
    {"ext": ".pdf", "feature": "PDF 正文提取", "module": "pypdf", "pip": "pypdf"},
    {"ext": ".docx", "feature": "Word(docx) 正文提取", "module": "docx", "pip": "python-docx"},
    {"ext": ".pptx", "feature": "PPT(pptx) 正文提取", "module": "pptx", "pip": "python-pptx"},
    {"ext": ".xlsx", "feature": "Excel(xlsx) 正文提取", "module": "openpyxl", "pip": "openpyxl"},
]


def _module_available(name: str) -> bool:
    import importlib
    try:
        importlib.import_module(name)
        return True
    except Exception:
        return False


def doctor(config: Optional[dict] = None, *, install: bool = False, index_url: Optional[str] = None,
           log: Optional[Callable[[str], None]] = None) -> dict:
    """自检上传/文档解析组件（pypdf / python-docx / python-pptx / openpyxl）。

    install=True 时对缺失项自动调用 bootstrap.pip_install 安装（只装缺的、装完复查可导入），
    对应“没有就自己装并会用”：不依赖用户手动配环境。图像/文本/音频/视频/压缩包与全部存储格式
    仅用标准库即可处理，本身不需要任何可选组件。
    """
    import importlib
    import sys as _sys

    def _log(m: str) -> None:
        if log is not None:
            log(m)

    out: dict = {"checked": len(OPTIONAL_PARSERS), "ok": [], "missing": [], "installed": [], "failed": []}
    for spec in OPTIONAL_PARSERS:
        item = {"ext": spec["ext"], "feature": spec["feature"], "module": spec["module"], "pip": spec["pip"]}
        if _module_available(spec["module"]):
            out["ok"].append(item)
            continue
        if not install:
            out["missing"].append({**item, "install_cmd": f"{_sys.executable} -m pip install {spec['pip']}"})
            continue
        try:
            from . import bootstrap as _bs
            _log(f"[attach] 缺少 {spec['pip']}（{spec['feature']}），正在自动安装…")
            _bs.pip_install([spec["pip"]], index_url=index_url)
            importlib.invalidate_caches()
            if _module_available(spec["module"]):
                out["ok"].append(item)
                out["installed"].append(item["pip"])
                _log(f"[attach] {spec['pip']} 安装完成")
            else:
                out["failed"].append({**item, "error": "pip 安装完成但仍无法导入"})
        except Exception as exc:
            out["failed"].append({**item, "error": f"{type(exc).__name__}: {exc}"})
    out["ready"] = not out["missing"] and not out["failed"]
    return out


# ---------------------------------------------------------------------------- 上下文拼装
def build_context(config: Optional[dict], att_ids: list, *, max_chars: Optional[int] = None,
                  per_item_chars: int = 2500) -> tuple[str, list[dict]]:
    cfg = attachments_cfg(config)
    budget = int(max_chars if max_chars is not None else cfg.get("max_text_chars") or 6000)
    parts: list[str] = []
    used: list[dict] = []
    total = 0
    for att_id in att_ids or []:
        rec = get_attachment(config, att_id)
        if not rec:
            continue
        text = read_text(config, att_id, max_chars=min(int(per_item_chars), max(200, budget - total)))
        if not text:
            text = str(rec.get("preview") or "")
        head = f"[附件{len(used) + 1}] 《{rec.get('name')}》({rec.get('kind')}, {rec.get('size', 0) // 1024} KB)"
        if rec.get("width") and rec.get("height"):
            head += f" {rec['width']}×{rec['height']}"
        block = head + "\n" + text[: max(0, budget - total - len(head) - 4)] + "\n\n"
        if total + len(block) > budget and used:
            break
        parts.append(block)
        total += len(block)
        used.append(rec)
    return "".join(parts).strip(), used


def format_reply(rec: dict) -> str:
    """把一次上传结果格式化成用户可读的中文提示。"""
    if not rec.get("ok"):
        return f"上传失败：{rec.get('error')}"
    if rec.get("duplicate"):
        return (f"已存在相同文件：《{rec.get('name')}》 (id={rec.get('id')}, {rec.get('kind')}, "
                f"{rec.get('size', 0) // 1024} KB)")
    kind_label = {"image": "图片", "document": "文档", "audio": "音频", "video": "视频", "archive": "压缩包",
                  "other": "文件"}.get(str(rec.get("kind")), str(rec.get("kind")))
    line = f"已上传{kind_label}：《{rec.get('name')}》 ({rec.get('size', 0) // 1024} KB, id={rec.get('id')})"
    if rec.get("chars"):
        line += f"，已提取正文 {rec['chars']} 字"
    if rec.get("pages") and int(rec.get("pages") or 0) > 1:
        line += f" / {rec['pages']} 页"
    if rec.get("width") and rec.get("height"):
        line += f"，尺寸 {rec['width']}×{rec['height']}"
    if rec.get("warning"):
        line += f"（提示：{str(rec['warning']).strip()[:120]}）"
    if rec.get("note"):
        line += f"（备注：{str(rec['note']).strip()[:120]}）"
    return line
