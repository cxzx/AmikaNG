"""图像生成模块（0.9.0）：吸收 dsh-image-gen 的能力，原生支持多提供商文生图/改图，无需 Node / DSH。

上游参考：https://github.com/shanliuling/dsh-image-gen （Apache-2.0）
- 提供商：openai（任意 OpenAI 兼容 /images/generations：OpenAI、Seedream、Grok、GLM 等）、
  gemini（generateContent 返回 inlineData 图片）、comfyui（本地工作流 JSON + {{prompt}} 占位符）、mock（离线占位图）。
- 能力：单张/批量生成（多提示词）、图生图编辑（OpenAI /images/edits 或 Gemini 参考图）、保存到输出目录并返回尺寸。
- 零第三方依赖：只用标准库 urllib；仅用内置 PNG 编码器生成 mock 图，方便离线测试。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import struct
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zlib
from pathlib import Path
from typing import Any, Optional

from .config import resolve_config_path

DEFAULT_IMAGE_GEN_CONFIG = {
    "enabled": True,
    "provider": "auto",
    "base_url": "",
    "api_key": "",
    "api_key_env": "AMIKA_IMAGE_API_KEY",
    "model": "",
    "size": "1024x1024",
    "quality": "",
    "style": "",
    "timeout_s": 180,
    "max_images": 4,
    "output_dir": "data/image_gen",
    "comfyui_url": "http://127.0.0.1:8188",
    "comfyui_workflow": "",
}

PROVIDER_CHOICES = ("auto", "openai", "gemini", "comfyui", "mock")


class ImageGenError(Exception):
    pass


def image_gen_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_IMAGE_GEN_CONFIG)
    raw = (config or {}).get("image_gen") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def _api_key(cfg: dict) -> str:
    key = str(cfg.get("api_key") or "").strip()
    if key:
        return key
    env = str(cfg.get("api_key_env") or "").strip()
    return os.environ.get(env, "").strip() if env else ""


def _output_dir(cfg: dict, config: Optional[dict], override: Optional[str | os.PathLike] = None) -> Path:
    raw = override or cfg.get("output_dir") or "data/image_gen"
    if config is not None:
        try:
            p = resolve_config_path(config, raw)
        except Exception:
            p = Path(str(raw)).expanduser().resolve()
    else:
        p = Path(str(raw)).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    return p


def parse_size(size: str, default: tuple[int, int] = (1024, 1024)) -> tuple[int, int]:
    m = re.match(r"^\s*(\d{2,5})\s*[x×*]\s*(\d{2,5})\s*$", str(size or ""), re.I)
    if not m:
        return default
    w, h = int(m.group(1)), int(m.group(2))
    if not (64 <= w <= 8192 and 64 <= h <= 8192):
        raise ImageGenError(f"尺寸超出范围：{size}（64~8192）")
    return w, h


def image_dimensions(data: bytes) -> tuple[Optional[int], Optional[int]]:
    """从 PNG / GIF / JPEG 头部读取尺寸（用于结果核验）。"""
    try:
        if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n":
            w, h = struct.unpack(">II", data[16:24])
            return int(w), int(h)
        if len(data) >= 10 and data[:6] in (b"GIF87a", b"GIF89a"):
            w, h = struct.unpack("<HH", data[6:10])
            return int(w), int(h)
        if len(data) >= 4 and data[:2] == b"\xff\xd8":
            i = 2
            while i + 9 < len(data):
                if data[i] != 0xFF:
                    i += 1
                    continue
                marker = data[i + 1]
                if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                    h, w = struct.unpack(">HH", data[i + 5:i + 9])
                    return int(w), int(h)
                if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                    i += 2
                    continue
                seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
                i += 2 + max(2, seg_len)
    except Exception:
        pass
    return None, None


# --------------------------------------------------------------------------- 离线占位图
def _png_chunk(tag: bytes, payload: bytes) -> bytes:
    return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)


def make_placeholder_png(prompt: str, width: int = 512, height: int = 512, seed: int = 0) -> bytes:
    """纯标准库生成的渐变占位 PNG（确定性：同一 prompt/seed 像素一致）。"""
    w, h = max(16, min(width, 1280)), max(16, min(height, 1280))
    digest = hashlib.sha256(f"{prompt}|{seed}".encode("utf-8")).digest()
    c1 = (digest[0], digest[1], digest[2])
    c2 = (digest[3], digest[4], digest[5])
    c3 = (digest[6], digest[7], digest[8])
    rows = bytearray()
    cx = (digest[9] / 255.0) * w
    cy = (digest[10] / 255.0) * h
    radius = (0.12 + digest[11] / 255.0 * 0.2) * min(w, h)
    for y in range(h):
        rows.append(0)
        ty = y / max(1, h - 1)
        for x in range(w):
            tx = x / max(1, w - 1)
            t = (tx + ty) / 2.0
            r = int(c1[0] * (1 - t) + c2[0] * t)
            g = int(c1[1] * (1 - t) + c2[1] * t)
            b = int(c1[2] * (1 - t) + c2[2] * t)
            # 中心圆形光斑 + 右下角斜纹，让占位图有构图而不是纯渐变
            if (x - cx) ** 2 + (y - cy) ** 2 < radius ** 2:
                r = min(255, int(r * 0.45 + c3[0] * 0.55))
                g = min(255, int(g * 0.45 + c3[1] * 0.55))
                b = min(255, int(b * 0.45 + c3[2] * 0.55))
            if (x + y) % 64 < 3 and tx > 0.6 and ty > 0.6:
                r, g, b = 245, 245, 245
            rows += bytes((r, g, b))
    raw = bytes(rows)
    compressed = zlib.compress(raw, 6)
    return (b"\x89PNG\r\n\x1a\n" +
            _png_chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) +
            _png_chunk(b"IDAT", compressed) +
            _png_chunk(b"IEND", b""))


class MockProvider:
    name = "mock"

    def __init__(self, cfg: dict):
        self.cfg = cfg

    def available(self) -> bool:
        return True

    def generate(self, prompt: str, *, n: int = 1, size: str = "1024x1024", model: str = "", **kw) -> list[dict]:
        w, h = parse_size(size)
        out = []
        for i in range(max(1, n)):
            data = make_placeholder_png(prompt, min(w, 768), min(h, 768), seed=i + int(kw.get("seed") or 0))
            out.append({"data": data, "mime": "image/png", "revised_prompt": prompt})
        return out

    def edit(self, prompt: str, image_path: str | os.PathLike, *, n: int = 1, size: str = "1024x1024",
             model: str = "", **kw) -> list[dict]:
        return self.generate(prompt, n=n, size=size, model=model, **kw)


# --------------------------------------------------------------------------- HTTP 小工具
def _http_post_json(url: str, payload: dict, *, headers: Optional[dict] = None, timeout: float = 60.0) -> dict:
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST", headers={
        "Content-Type": "application/json", "Accept": "application/json",
        "User-Agent": "AmikaNG-image-gen/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise ImageGenError(f"图像服务返回 HTTP {exc.code}：{body or exc.reason}") from exc
    except Exception as exc:
        raise ImageGenError(f"图像服务请求失败：{type(exc).__name__}: {exc}") from exc
    try:
        obj = json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as exc:
        raise ImageGenError(f"图像服务返回无法解析的 JSON：{raw[:200]!r}") from exc
    if not isinstance(obj, dict):
        raise ImageGenError("图像服务返回格式异常")
    return obj


def _http_get_bytes(url: str, *, timeout: float = 60.0, headers: Optional[dict] = None,
                    max_bytes: int = 40_000_000) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "AmikaNG-image-gen/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read(max_bytes + 1)
    except Exception as exc:
        raise ImageGenError(f"下载生成图片失败：{type(exc).__name__}: {exc}") from exc
    if len(data) > max_bytes:
        raise ImageGenError("生成图片超过大小上限")
    return data


def _encode_multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----AmikaNG" + uuid.uuid4().hex
    chunks: list[bytes] = []
    for k, v in (fields or {}).items():
        if v is None:
            continue
        chunks.append(f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{str(v)}\r\n".encode("utf-8"))
    for k, (filename, content, mime) in (files or {}).items():
        chunks.append((f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"; filename=\"{filename}\"\r\n"
                       f"Content-Type: {mime}\r\n\r\n").encode("utf-8"))
        chunks.append(content)
        chunks.append(b"\r\n")
    chunks.append(f"--{boundary}--\r\n".encode("utf-8"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _http_post_multipart(url: str, fields: dict, files: dict, *, headers: Optional[dict] = None,
                         timeout: float = 120.0) -> dict:
    body, ctype = _encode_multipart(fields, files)
    req = urllib.request.Request(url, data=body, method="POST",
                                 headers={"Content-Type": ctype, "Accept": "application/json",
                                          "User-Agent": "AmikaNG-image-gen/1.0", **(headers or {})})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:
            pass
        raise ImageGenError(f"图像服务返回 HTTP {exc.code}：{detail or exc.reason}") from exc
    except Exception as exc:
        raise ImageGenError(f"图像服务请求失败：{type(exc).__name__}: {exc}") from exc
    try:
        return json.loads(raw.decode("utf-8", errors="replace"))
    except Exception as exc:
        raise ImageGenError("图像服务返回无法解析的 JSON") from exc


# --------------------------------------------------------------------------- OpenAI 兼容
class OpenAICompatibleProvider:
    name = "openai"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = str(cfg.get("base_url") or "https://api.openai.com/v1").rstrip("/")
        self.key = _api_key(cfg)
        self.model = str(cfg.get("model") or "gpt-image-1").strip()
        self.timeout = float(cfg.get("timeout_s") or 180)

    def available(self) -> bool:
        return bool(self.base)

    def _headers(self) -> dict:
        h = {}
        if self.key:
            h["Authorization"] = f"Bearer {self.key}"
        return h

    def _endpoint(self, suffix: str) -> str:
        if self.base.endswith("/images"):
            return self.base + suffix
        return self.base + "/images" + suffix

    def _parse(self, obj: dict) -> list[dict]:
        items = obj.get("data") or obj.get("images") or []
        out: list[dict] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            data = None
            if item.get("b64_json"):
                try:
                    data = base64.b64decode(item["b64_json"])
                except Exception as exc:
                    raise ImageGenError(f"图像 base64 解码失败：{exc}") from exc
            elif item.get("url"):
                data = _http_get_bytes(str(item["url"]), timeout=self.timeout)
            if data:
                out.append({"data": data, "mime": "image/png", "revised_prompt": item.get("revised_prompt") or ""})
        if not out:
            err = obj.get("error") or obj.get("message") or ""
            raise ImageGenError(f"图像服务没有返回图片：{err or str(obj)[:200]}")
        return out

    def generate(self, prompt: str, *, n: int = 1, size: str = "1024x1024", model: str = "", **kw) -> list[dict]:
        payload: dict[str, Any] = {"model": (model or self.model), "prompt": prompt, "n": max(1, int(n)),
                                   "size": size}
        if self.cfg.get("quality"):
            payload["quality"] = self.cfg["quality"]
        if self.cfg.get("style"):
            payload["style"] = self.cfg["style"]
        am = str(payload["model"])
        if not am.startswith("gpt-image"):
            payload["response_format"] = "b64_json"
        url = self._endpoint("/generations")
        try:
            obj = _http_post_json(url, payload, headers=self._headers(), timeout=self.timeout)
        except ImageGenError:
            if "response_format" in payload:
                payload.pop("response_format", None)
                obj = _http_post_json(url, payload, headers=self._headers(), timeout=self.timeout)
            else:
                raise
        return self._parse(obj)

    def edit(self, prompt: str, image_path: str | os.PathLike, *, n: int = 1, size: str = "1024x1024",
             model: str = "", **kw) -> list[dict]:
        p = Path(image_path)
        if not p.is_file():
            raise ImageGenError(f"参考图片不存在：{image_path}")
        data = p.read_bytes()
        mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else ("image/jpeg" if data[:2] == b"\xff\xd8" else "application/octet-stream")
        fields = {"model": (model or self.model), "prompt": prompt, "n": str(max(1, int(n))), "size": size}
        obj = _http_post_multipart(self._endpoint("/edits"), fields, {"image": (p.name, data, mime)},
                                   headers=self._headers(), timeout=self.timeout)
        return self._parse(obj)


# --------------------------------------------------------------------------- Gemini
class GeminiImageProvider:
    name = "gemini"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = str(cfg.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.key = _api_key(cfg)
        self.model = str(cfg.get("model") or "gemini-2.5-flash-image").strip()
        self.timeout = float(cfg.get("timeout_s") or 180)

    def available(self) -> bool:
        return bool(self.key)

    def _call(self, prompt: str, *, n: int = 1, model: str = "", ref_images: Optional[list[Path]] = None) -> list[dict]:
        if not self.key:
            raise ImageGenError("Gemini 图像生成需要配置 image_gen.api_key 或 AMIKA_IMAGE_API_KEY")
        parts: list[dict] = [{"text": prompt}]
        for ref in (ref_images or []):
            data = ref.read_bytes()
            mime = "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg"
            parts.append({"inline_data": {"mime_type": mime, "data": base64.b64encode(data).decode("ascii")}})
        url = f"{self.base}/models/{urllib.parse.quote(model or self.model)}:generateContent"
        headers = {"x-goog-api-key": self.key}
        out: list[dict] = []
        for _ in range(max(1, int(n))):
            obj = _http_post_json(url, {"contents": [{"role": "user", "parts": parts}],
                                        "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]}},
                                  headers=headers, timeout=self.timeout)
            got = False
            for cand in (obj.get("candidates") or []):
                for part in ((cand.get("content") or {}).get("parts") or []):
                    inline = part.get("inlineData") or part.get("inline_data") or {}
                    b64 = inline.get("data")
                    if b64:
                        try:
                            data = base64.b64decode(b64)
                        except Exception:
                            continue
                        out.append({"data": data, "mime": inline.get("mimeType") or inline.get("mime_type") or "image/png",
                                    "revised_prompt": ""})
                        got = True
                        break
                if got:
                    break
            if not got:
                err = ((obj.get("error") or {}).get("message") if isinstance(obj.get("error"), dict) else obj.get("error"))
                raise ImageGenError(f"Gemini 没有返回图片：{err or str(obj)[:200]}")
        return out

    def generate(self, prompt: str, *, n: int = 1, size: str = "1024x1024", model: str = "", **kw) -> list[dict]:
        return self._call(prompt, n=n, model=model)

    def edit(self, prompt: str, image_path: str | os.PathLike, *, n: int = 1, size: str = "1024x1024",
             model: str = "", **kw) -> list[dict]:
        p = Path(image_path)
        if not p.is_file():
            raise ImageGenError(f"参考图片不存在：{image_path}")
        return self._call(prompt, n=n, model=model, ref_images=[p])


# --------------------------------------------------------------------------- ComfyUI
class ComfyUIProvider:
    name = "comfyui"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.base = str(cfg.get("comfyui_url") or "http://127.0.0.1:8188").rstrip("/")
        self.workflow_path = str(cfg.get("comfyui_workflow") or "").strip()
        self.timeout = float(cfg.get("timeout_s") or 180)

    def available(self) -> bool:
        return bool(self.workflow_path)

    def _load_workflow(self) -> str:
        if not self.workflow_path:
            raise ImageGenError("ComfyUI 需要配置 image_gen.comfyui_workflow（API 格式工作流 JSON，含 {{prompt}}）")
        p = Path(self.workflow_path)
        if not p.is_file():
            raise ImageGenError(f"ComfyUI 工作流文件不存在：{self.workflow_path}")
        return p.read_text(encoding="utf-8", errors="replace")

    def generate(self, prompt: str, *, n: int = 1, size: str = "1024x1024", model: str = "", **kw) -> list[dict]:
        tpl = self._load_workflow()
        w, h = parse_size(size)
        client_id = uuid.uuid4().hex
        out: list[dict] = []
        for i in range(max(1, int(n))):
            seed = int(kw.get("seed") or (int(hashlib.sha256(prompt.encode("utf-8")).hexdigest()[:8], 16) + i)) % 2_147_483_647
            filled = (tpl.replace("{{prompt}}", json.dumps(prompt, ensure_ascii=False)[1:-1])
                         .replace("{{width}}", str(w)).replace("{{height}}", str(h))
                         .replace("{{seed}}", str(seed)))
            try:
                workflow = json.loads(filled)
            except Exception as exc:
                raise ImageGenError(f"ComfyUI 工作流 JSON 无效：{exc}") from exc
            obj = _http_post_json(f"{self.base}/prompt", {"prompt": workflow, "client_id": client_id}, timeout=self.timeout)
            pid = obj.get("prompt_id")
            if not pid:
                raise ImageGenError(f"ComfyUI 未返回 prompt_id：{str(obj)[:200]}")
            deadline = time.time() + self.timeout
            outputs = None
            while time.time() < deadline:
                try:
                    hist = json.loads(_http_get_bytes(f"{self.base}/history/{pid}", timeout=15).decode("utf-8", errors="replace"))
                except Exception:
                    hist = {}
                entry = hist.get(pid) if isinstance(hist, dict) else None
                if entry:
                    outputs = (entry.get("outputs") or {})
                    status = entry.get("status") or {}
                    if status.get("status_str") == "error":
                        raise ImageGenError("ComfyUI 执行工作流失败")
                    if outputs:
                        break
                time.sleep(0.6)
            if not outputs:
                raise ImageGenError("ComfyUI 生成超时或没有输出图片")
            got = False
            for node in outputs.values():
                for im in (node.get("images") or []):
                    q = urllib.parse.urlencode({"filename": im.get("filename", ""), "subfolder": im.get("subfolder", ""),
                                                "type": im.get("type", "output")})
                    data = _http_get_bytes(f"{self.base}/view?{q}", timeout=self.timeout)
                    out.append({"data": data, "mime": "image/png", "revised_prompt": ""})
                    got = True
                    break
                if got:
                    break
            if not got:
                raise ImageGenError("ComfyUI 输出中没有图片")
        return out

    def edit(self, prompt: str, image_path: str | os.PathLike, *, n: int = 1, size: str = "1024x1024",
             model: str = "", **kw) -> list[dict]:
        raise ImageGenError("ComfyUI 图生图请在自定义工作流中使用 LoadImage 节点并通过占位符扩展；当前仅支持文生图工作流")


def provider_for(cfg: dict, provider: Optional[str] = None):
    name = str(provider or cfg.get("provider") or "auto").strip().lower()
    if name in ("dashscope", "seedream", "grok", "glm", "openai-compatible", "openai_compatible"):
        name = "openai"
    if name == "auto":
        if cfg.get("comfyui_workflow"):
            name = "comfyui"
        elif _api_key(cfg):
            base = str(cfg.get("base_url") or "")
            name = "gemini" if ("googleapis.com" in base or str(cfg.get("model") or "").lower().startswith("gemini")) else "openai"
        else:
            name = ""
    if name == "mock":
        return MockProvider(cfg)
    if name == "openai":
        return OpenAICompatibleProvider(cfg)
    if name == "gemini":
        return GeminiImageProvider(cfg)
    if name == "comfyui":
        return ComfyUIProvider(cfg)
    raise ImageGenError("未配置图像生成服务：请在 config.json 的 image_gen 中设置 provider/base_url/api_key/model，"
                        "或把 provider 设为 mock 使用离线占位图")


def status(config: Optional[dict] = None) -> dict:
    cfg = image_gen_cfg(config or {})
    key = _api_key(cfg)
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "provider": cfg.get("provider") or "auto",
        "base_url": cfg.get("base_url") or "",
        "model": cfg.get("model") or "",
        "api_key_configured": bool(key),
        "comfyui_url": cfg.get("comfyui_url") or "",
        "comfyui_workflow_configured": bool(cfg.get("comfyui_workflow")),
        "output_dir": cfg.get("output_dir") or "data/image_gen",
        "providers_ready": {
            "openai": bool(cfg.get("base_url") or key),
            "gemini": bool(key),
            "comfyui": bool(cfg.get("comfyui_workflow")),
            "mock": True,
        },
        "sizes_supported": ["512x512", "1024x1024", "1536x1024", "1024x1536", "1792x1024", "1024x1792"],
    }


def _ext_for(data: bytes, mime: str = "") -> str:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return ".png"
    if data[:2] == b"\xff\xd8":
        return ".jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return ".gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    mt = str(mime or "").lower()
    if "jpeg" in mt:
        return ".jpg"
    if "webp" in mt:
        return ".webp"
    if "gif" in mt:
        return ".gif"
    return ".png"


def generate_images(prompt: str, *, count: int = 1, size: Optional[str] = None, provider: Optional[str] = None,
                    model: Optional[str] = None, config: Optional[dict] = None,
                    output_dir: Optional[str | os.PathLike] = None, name: Optional[str] = None,
                    seed: Optional[int] = None) -> dict:
    """生成一张或多张图片并保存。返回 {ok, provider, model, prompt, images:[...]}。"""
    cfg = image_gen_cfg(config or {})
    if not cfg.get("enabled", True):
        raise ImageGenError("图像生成模块已禁用（image_gen.enabled=false）")
    text = str(prompt or "").strip()
    if not text:
        raise ImageGenError("提示词为空")
    max_n = int(cfg.get("max_images") or 4)
    n = max(1, min(int(count or 1), max_n))
    sz = str(size or cfg.get("size") or "1024x1024")
    parse_size(sz)  # 校验
    prov = provider_for(cfg, provider)
    used_model = str(model or cfg.get("model") or ("dall-e-3" if prov.name == "openai" else
                                                   "gemini-2.5-flash-image" if prov.name == "gemini" else prov.name))
    results = prov.generate(text, n=n, size=sz, model=used_model, seed=seed)
    out_dir = _output_dir(cfg, config, output_dir)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    base = re.sub(r"[^A-Za-z0-9_\-\u4e00-\u9fff]+", "_", (name or "img")).strip("_")[:32] or "img"
    images = []
    for i, item in enumerate(results):
        data = item.get("data") or b""
        if not data:
            continue
        ext = _ext_for(data, item.get("mime") or "")
        digest = hashlib.sha1(data).hexdigest()[:8]
        fn = f"{base}_{stamp}_{i + 1}_{digest}{ext}"
        path = out_dir / fn
        path.write_bytes(data)
        w, h = image_dimensions(data)
        images.append({"path": str(path), "filename": fn, "bytes": len(data),
                       "width": w, "height": h, "mime": item.get("mime") or "image/png",
                       "revised_prompt": item.get("revised_prompt") or ""})
    if not images:
        raise ImageGenError("提供商未返回可用图片数据")
    return {"ok": True, "provider": prov.name, "model": used_model, "prompt": text, "size": sz,
            "count": len(images), "images": images, "output_dir": str(out_dir)}


def generate_batch(prompts: list[str], *, config: Optional[dict] = None, provider: Optional[str] = None,
                   size: Optional[str] = None, model: Optional[str] = None,
                   output_dir: Optional[str | os.PathLike] = None) -> dict:
    """一条消息批量生成一组图：逐个提示词生成，单个失败不拖垮整组。"""
    cfg = image_gen_cfg(config or {})
    max_n = int(cfg.get("max_images") or 4)
    items: list[dict] = []
    ok_count = 0
    for idx, p in enumerate([str(x).strip() for x in prompts if str(x).strip()][:max(1, max_n*2)]):
        try:
            res = generate_images(p, count=1, size=size, provider=provider, model=model, config=config,
                                  output_dir=output_dir, name=f"batch_{idx + 1:02d}")
            items.append({"prompt": p, **res})
            ok_count += 1
        except Exception as exc:
            items.append({"prompt": p, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return {"ok": ok_count > 0, "requested": len(items), "succeeded": ok_count, "items": items}


def edit_image(prompt: str, image_path: str | os.PathLike, *, count: int = 1, size: Optional[str] = None,
               provider: Optional[str] = None, model: Optional[str] = None, config: Optional[dict] = None,
               output_dir: Optional[str | os.PathLike] = None) -> dict:
    """参考图改图（OpenAI /images/edits、Gemini inline 参考图、mock）。"""
    cfg = image_gen_cfg(config or {})
    if not cfg.get("enabled", True):
        raise ImageGenError("图像生成模块已禁用")
    text = str(prompt or "").strip()
    if not text:
        raise ImageGenError("改图提示词为空")
    p = Path(image_path)
    if not p.is_file():
        raise ImageGenError(f"参考图片不存在：{image_path}")
    sz = str(size or cfg.get("size") or "1024x1024")
    parse_size(sz)
    prov = provider_for(cfg, provider)
    used_model = str(model or cfg.get("model") or ("gpt-image-1" if prov.name == "openai" else
                                                   "gemini-2.5-flash-image" if prov.name == "gemini" else prov.name))
    results = prov.edit(text, p, n=max(1, min(int(count or 1), int(cfg.get("max_images") or 4))), size=sz, model=used_model)
    out_dir = _output_dir(cfg, config, output_dir)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    images = []
    for i, item in enumerate(results):
        data = item.get("data") or b""
        if not data:
            continue
        ext = _ext_for(data, item.get("mime") or "")
        digest = hashlib.sha1(data).hexdigest()[:8]
        fn = f"edit_{stamp}_{i + 1}_{digest}{ext}"
        path = out_dir / fn
        path.write_bytes(data)
        w, h = image_dimensions(data)
        images.append({"path": str(path), "filename": fn, "bytes": len(data), "width": w, "height": h,
                       "mime": item.get("mime") or "image/png", "revised_prompt": item.get("revised_prompt") or ""})
    if not images:
        raise ImageGenError("提供商未返回改图结果")
    return {"ok": True, "provider": prov.name, "model": used_model, "prompt": text, "source": str(p.resolve()),
            "size": sz, "count": len(images), "images": images, "output_dir": str(out_dir)}