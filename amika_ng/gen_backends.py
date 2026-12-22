"""生成后端适配器契约（clean-room：只借鉴 topic:jimeng 生态的“统一契约 + 失败模式校验 + 提示词模板”思想，不复制第三方源码）。

设计目标
- 统一的请求/结果契约：`GenRequest` / `GenResult`，kind ∈ image | image_edit | video；
- 可替换的后端：即梦 CLI 适配器（JimengCliBackend，外部命令按约定 argv 调用）、现有图像生成模块（ImageGenBackend）、
  离线兜底（OfflineMockBackend 占位图）；按 `prefer` 链式回退，任一后端失败自动换下一个；
- 失败模式校验表：请求前 `validate_request`（空提示词/超长/数量越界/尺寸/参考图缺失…），产出后 `validate_result`
  （无资产/文件缺失/空文件/魔数不对/数量不足…）；error 级问题直接拦截，warn 级放行并记录；
- 提示词模板：`render_prompt(template_id, **slots)`，模板化槽位避免手写散乱提示词。

诚实边界：即梦侧没有内置密钥/无官方 SDK 直连；`JimengCliBackend` 只按约定命令调用（`AMIKA_JIMENG_CMD` 或
config.gen_backends.jimeng_cmd 配置），未配置即视为不可用并回退到其它后端，不做任何绕过鉴权的操作。
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

KINDS = ("image", "image_edit", "video")
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".webm", ".mov", ".mkv"}

# --------------------------------------------------------------------------- 契约

@dataclass
class GenRequest:
    kind: str = "image"
    prompt: str = ""
    count: int = 1
    size: str = "1024x1024"
    reference_images: list[str] = field(default_factory=list)
    duration: Optional[float] = None   # 视频秒数（kind=video）
    seed: Optional[int] = None
    template: str = ""
    template_slots: dict = field(default_factory=dict)
    output_dir: Optional[str] = None
    name: str = "gen"


@dataclass
class GenResult:
    ok: bool
    provider: str = ""
    kind: str = "image"
    assets: list[str] = field(default_factory=list)   # 本地绝对路径或 URL
    meta: dict = field(default_factory=dict)
    error: str = ""
    attempts: list[dict] = field(default_factory=list)
    findings: list[dict] = field(default_factory=list)


def _finding(fid: str, message: str, severity: str = "error") -> dict:
    return {"id": fid, "severity": severity, "message": message}


def _classify(text) -> dict:
    """错误文本 → 失败分诊（category/hint/retryable）。"""
    try:
        from .prompt_contract import classify_failure
        return classify_failure(str(text))
    except Exception:
        return {"category": "unknown", "hint": "", "retryable": False}


# --------------------------------------------------------------------------- 校验表
MAX_PROMPT_CHARS = {"image": 2000, "image_edit": 2000, "video": 3000}
MAX_REFS = 4
DEFAULT_DURATION_LIMIT = 30.0


def validate_request(req: GenRequest, outputs: Optional[dict] = None) -> list[dict]:
    """请求前校验：返回 findings 列表（severity=error 拦截，warn 放行）。"""
    out: list[dict] = []
    kind = str(req.kind or "").lower()
    if kind not in KINDS:
        out.append(_finding("req.kind_unknown", f"不支持的生成类型：{req.kind!r}（可选 {KINDS}）"))
    prompt = str(req.prompt or "").strip()
    if not prompt:
        out.append(_finding("req.prompt_empty", "提示词为空"))
    else:
        limit = MAX_PROMPT_CHARS.get(kind, 2000)
        if len(prompt) > limit:
            out.append(_finding("req.prompt_too_long", f"提示词过长（{len(prompt)} > {limit} 字）"))
        elif len(prompt) < 3:
            out.append(_finding("req.prompt_too_short", "提示词过短，生成结果可能不可控", "warn"))
    # 提示词契约 lint（字符预算 / 高风险措辞 / 视频时间轴）
    try:
        from .prompt_contract import lint_prompt
        seen_ids = {x["id"] for x in out}
        for f in lint_prompt(prompt, kind=kind):
            if f["id"] not in seen_ids:
                out.append(f); seen_ids.add(f["id"])
    except Exception:
        pass
    try:
        cnt = int(req.count)
    except (TypeError, ValueError):
        cnt = 0
    if cnt < 1 or cnt > 8:
        out.append(_finding("req.count_out_of_range", f"数量越界：{req.count!r}（允许 1~8）"))
    if kind in ("image", "image_edit"):
        try:
            from .image_gen import parse_size
            w, h = parse_size(str(req.size or "1024x1024"))
            ratio = max(w, h) / max(1, min(w, h))
            if ratio > 4.0:
                out.append(_finding("req.aspect_extreme", f"宽高比过于极端（{w}x{h}，最大 4:1）"))
            if min(w, h) < 256:
                out.append(_finding("req.size_too_small", f"尺寸过小（{w}x{h}，最小边 256）", "warn"))
        except Exception as e:
            out.append(_finding("req.size_invalid", f"尺寸无效：{req.size!r}（{type(e).__name__}）"))
    if kind == "video" and req.duration is not None:
        try:
            d = float(req.duration)
            if d <= 0 or d > DEFAULT_DURATION_LIMIT:
                out.append(_finding("req.duration_invalid", f"视频时长越界：{req.duration!r}（0~{DEFAULT_DURATION_LIMIT}s）"))
        except (TypeError, ValueError):
            out.append(_finding("req.duration_invalid", f"视频时长非法：{req.duration!r}"))
    refs = list(req.reference_images or [])
    if len(refs) > MAX_REFS:
        out.append(_finding("req.ref_too_many", f"参考图过多（{len(refs)} > {MAX_REFS}）"))
    for r in refs:
        s = str(r or "").strip()
        if not s:
            out.append(_finding("req.ref_empty", "参考图路径为空")); continue
        if s.lower().startswith(("http://", "https://")):
            continue
        p = Path(s)
        if not p.is_file():
            out.append(_finding("req.ref_missing", f"参考图不存在：{s}"))
        elif p.stat().st_size == 0:
            out.append(_finding("req.ref_empty_file", f"参考图为空文件：{s}"))
    if kind == "image_edit" and not refs:
        out.append(_finding("req.edit_no_ref", "image_edit 需要至少 1 张参考图"))
    return out


def _sniff_kind(path: Path) -> str:
    try:
        head = path.read_bytes()[:16]
    except OSError:
        return ""
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:2] == b"BM":
        return "bmp"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    return ""


def validate_result(res: GenResult, req: Optional[GenRequest] = None) -> list[dict]:
    """产出校验：资产存在/非空/魔数匹配/数量达标。"""
    out: list[dict] = []
    assets = list(res.assets or [])
    if not res.ok:
        out.append(_finding("res.backend_failed", res.error or "后端返回失败"))
        return out
    if not assets:
        out.append(_finding("res.no_assets", "后端返回成功但没有任何资产"))
        return out
    want_video = (req is not None and str(req.kind).lower() == "video")
    for a in assets:
        s = str(a or "").strip()
        if not s:
            out.append(_finding("res.asset_empty", "资产路径为空")); continue
        if s.lower().startswith(("http://", "https://")):
            continue
        p = Path(s)
        if not p.is_file():
            out.append(_finding("res.asset_missing", f"资产文件不存在：{s}")); continue
        size = p.stat().st_size
        if size == 0:
            out.append(_finding("res.asset_zero_bytes", f"资产文件为 0 字节：{s}")); continue
        if size < 100:
            out.append(_finding("res.asset_tiny", f"资产文件异常小（{size} 字节）：{s}", "warn"))
        sniff = _sniff_kind(p)
        ext = p.suffix.lower()
        if want_video:
            if (ext in IMAGE_EXT) or sniff in ("png", "jpeg", "webp", "gif", "bmp"):
                out.append(_finding("res.video_got_image", f"要求视频但拿到图片：{s}"))
            elif ext in VIDEO_EXT and sniff not in ("mp4", "webm"):
                out.append(_finding("res.asset_bad_magic", f"视频文件魔数不匹配：{s}（sniff={sniff or '未知'}）", "warn"))
        else:
            if ext in VIDEO_EXT:
                out.append(_finding("res.image_got_video", f"要求图片但拿到视频：{s}"))
            elif ext in IMAGE_EXT and sniff == "":
                out.append(_finding("res.asset_bad_magic", f"图片文件魔数不匹配：{s}"))
    if req is not None:
        try:
            want = int(req.count or 1)
        except (TypeError, ValueError):
            want = 1
        if len(assets) < want:
            out.append(_finding("res.count_short", f"数量不足：要 {want} 张，得到 {len(assets)}", "warn"))
    return out


def has_errors(findings) -> bool:
    return any(f.get("severity") == "error" for f in (findings or []))


def is_deliverable(res: GenResult, req: Optional[GenRequest] = None) -> bool:
    return bool(res.ok) and not has_errors(validate_result(res, req))


# --------------------------------------------------------------------------- 提示词模板
PROMPT_TEMPLATES = {
    "character_keyframe": "角色关键帧：{subject}，{action}，{scene}，{lighting}，{style}，竖构图 9:16，画面干净无文字",
    "scene_establishing": "场景定场：{scene}，{time_of_day}，{weather}，{mood}，{style}，宽幅 16:9，画面无人物文字",
    "product_shot": "商品主图：{product}，{angle}，{background}，{lighting}，{style}，主体居中，无多余文字",
    "storyboard_shot": "分镜 {shot_no}：{shot_desc}；机位 {camera}；时长 {seconds} 秒；{style}",
    "image_edit": "在保留主体不变的前提下：{instruction}",
}


def render_prompt(template_id: str, **slots) -> str:
    """按模板 id 填充槽位；缺槽位报错并列出缺失项。"""
    tpl = PROMPT_TEMPLATES.get(str(template_id or ""))
    if tpl is None:
        raise KeyError(f"未知提示词模板：{template_id!r}（可选 {sorted(PROMPT_TEMPLATES)}）")
    missing = [k for k in _slots_of(tpl) if k not in slots]
    if missing:
        raise ValueError("缺少模板槽位：" + "、".join(missing))
    vals = {k: ("" if slots.get(k) is None else str(slots.get(k))) for k in _slots_of(tpl)}
    return tpl.format(**vals).strip()


def _slots_of(tpl: str) -> list[str]:
    import string
    return [fname for _, fname, _, _ in string.Formatter().parse(tpl) if fname]


# --------------------------------------------------------------------------- 后端实现

class GenBackend:
    name = "base"
    kinds: tuple = KINDS

    def supports(self, kind: str) -> bool:
        return str(kind or "").lower() in self.kinds

    def available(self) -> bool:
        return True

    def generate(self, req: GenRequest) -> GenResult:  # pragma: no cover - 接口
        raise NotImplementedError


class OfflineMockBackend(GenBackend):
    """离线兜底：只为图片生成占位 PNG（不需要任何网络/密钥）。"""

    name = "mock"
    kinds = ("image",)

    def __init__(self, config: Optional[dict] = None):
        self.config = config or {}

    def generate(self, req: GenRequest) -> GenResult:
        try:
            from .image_gen import make_placeholder_png, parse_size
        except Exception as e:  # pragma: no cover
            return GenResult(ok=False, provider=self.name, kind=req.kind, error=f"占位图模块不可用：{e}")
        out_dir = Path(req.output_dir) if req.output_dir else Path("data/gen_backends/mock")
        out_dir.mkdir(parents=True, exist_ok=True)
        try:
            w, h = parse_size(str(req.size or "512x512"))
        except Exception:
            w, h = 512, 512
        assets = []
        n = max(1, min(int(req.count or 1), 8))
        for i in range(n):
            data = make_placeholder_png(req.prompt or "mock", width=min(w, 512), height=min(h, 512), seed=(req.seed or 0) + i)
            p = out_dir / f"{req.name}_{time.strftime('%Y%m%d_%H%M%S')}_{uuid.uuid4().hex[:6]}_{i + 1}.png"
            p.write_bytes(data)
            assets.append(str(p.resolve()))
        return GenResult(ok=True, provider=self.name, kind="image", assets=assets,
                         meta={"offline": True, "size": f"{w}x{h}"})


class ImageGenBackend(GenBackend):
    """复用现有 image_gen 模块（OpenAI 兼容 / Gemini / ComfyUI）。"""

    name = "image_gen"
    kinds = ("image", "image_edit")

    def __init__(self, config: Optional[dict] = None):
        self.config = config or {}

    def _status(self) -> dict:
        try:
            from .image_gen import status
            return status(self.config)
        except Exception:
            return {}

    def available(self) -> bool:
        st = self._status()
        ready = st.get("providers_ready") or {}
        return bool(st.get("enabled", True)) and any(bool(ready.get(k)) for k in ("openai", "gemini", "comfyui"))

    def generate(self, req: GenRequest) -> GenResult:
        try:
            from . import image_gen as ig
        except Exception as e:  # pragma: no cover
            return GenResult(ok=False, provider=self.name, kind=req.kind, error=f"image_gen 不可用：{e}")
        try:
            if req.kind == "image_edit":
                res = ig.edit_image(req.prompt, req.reference_images[0], count=int(req.count or 1), size=req.size,
                                    config=self.config, output_dir=req.output_dir, name=req.name, seed=req.seed)
            else:
                res = ig.generate_images(req.prompt, count=int(req.count or 1), size=req.size, config=self.config,
                                         output_dir=req.output_dir, name=req.name, seed=req.seed)
        except Exception as e:
            return GenResult(ok=False, provider=self.name, kind=req.kind, error=f"{type(e).__name__}: {e}")
        assets = [str(im.get("path")) for im in (res.get("images") or res.get("results") or []) if isinstance(im, dict) and im.get("path")]
        return GenResult(ok=bool(res.get("ok", bool(assets))), provider=self.name, kind=req.kind, assets=assets,
                         meta={"model": res.get("model", ""), "size": res.get("size", ""), "prompt": req.prompt})


class JimengCliBackend(GenBackend):
    """即梦（Dreamina）外部 CLI 适配器契约：按约定 argv 调外部命令，不做任何鉴权绕过。

    命令来源：config.gen_backends.jimeng_cmd 或环境变量 AMIKA_JIMENG_CMD（字符串按 shlex 拆分，或列表）。
    调用约定：<cmd...> --kind image|image_edit|video --prompt <p> --size <sz> --count <n> --out-dir <dir>
              [--ref <path>]... [--duration <sec>] [--seed <n>]
    产出约定：退出码 0，且在本次调用期间于 --out-dir 下新写入的图片/视频文件即视为产出。
    """

    name = "jimeng"
    kinds = KINDS
    IMAGE_TIMEOUT = 300
    VIDEO_TIMEOUT = 900

    def __init__(self, config: Optional[dict] = None, cmd=None):
        self.config = config or {}
        if cmd is None:
            gb = (self.config.get("gen_backends") or {}) if isinstance(self.config, dict) else {}
            cmd = gb.get("jimeng_cmd") or os.environ.get("AMIKA_JIMENG_CMD") or ""
        if isinstance(cmd, str):
            cmd = shlex.split(cmd, posix=(os.name != "nt"))
        self.cmd = [str(c) for c in (cmd or []) if str(c).strip()]

    def available(self) -> bool:
        if not self.cmd:
            return False
        exe = self.cmd[0]
        return bool(shutil.which(exe) or Path(exe).is_file())

    def _argv(self, req: GenRequest, out_dir: Path) -> list[str]:
        argv = list(self.cmd) + ["--kind", str(req.kind), "--prompt", str(req.prompt), "--size", str(req.size),
                                 "--count", str(int(req.count or 1)), "--out-dir", str(out_dir)]
        for r in (req.reference_images or []):
            argv += ["--ref", str(r)]
        if req.duration is not None:
            argv += ["--duration", str(req.duration)]
        if req.seed is not None:
            argv += ["--seed", str(req.seed)]
        return argv

    def generate(self, req: GenRequest) -> GenResult:
        if not self.available():
            return GenResult(ok=False, provider=self.name, kind=req.kind,
                             error="即梦 CLI 未配置或不可执行（设置 config.gen_backends.jimeng_cmd 或 AMIKA_JIMENG_CMD）")
        out_dir = Path(req.output_dir) if req.output_dir else Path("data/gen_backends/jimeng")
        out_dir.mkdir(parents=True, exist_ok=True)
        before = {str(p) for p in out_dir.iterdir()} if out_dir.exists() else set()
        t0 = time.time()
        timeout = self.VIDEO_TIMEOUT if req.kind == "video" else self.IMAGE_TIMEOUT
        try:
            proc = subprocess.run(self._argv(req, out_dir), capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            return GenResult(ok=False, provider=self.name, kind=req.kind, error=f"即梦 CLI 超时（>{timeout}s）",
                             meta={"failure": _classify("timeout")})
        except Exception as e:
            return GenResult(ok=False, provider=self.name, kind=req.kind, error=f"{type(e).__name__}: {e}",
                             meta={"failure": _classify(e)})
        if proc.returncode != 0:
            tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or [""]
            return GenResult(ok=False, provider=self.name, kind=req.kind,
                             error=f"即梦 CLI 退出码 {proc.returncode}：{tail[0][:200]}",
                             meta={"failure": _classify(f"{proc.stderr}\n{proc.stdout}")})
        new_files = []
        for p in sorted(out_dir.iterdir()):
            if not p.is_file():
                continue
            try:
                fresh = (str(p) not in before) or (p.stat().st_mtime >= t0 - 0.5)
            except OSError:
                fresh = False
            if fresh and p.suffix.lower() in (IMAGE_EXT | VIDEO_EXT):
                new_files.append(str(p.resolve()))
        return GenResult(ok=bool(new_files), provider=self.name, kind=req.kind, assets=new_files,
                         meta={"stdout": (proc.stdout or "")[-400:], "argv": self._argv(req, out_dir)})


DEFAULT_REGISTRY = {"jimeng": JimengCliBackend, "image_gen": ImageGenBackend, "mock": OfflineMockBackend}


def resolve_chain(kind: str, config: Optional[dict] = None, prefer: Optional[list[str]] = None,
                  registry: Optional[dict] = None) -> list[GenBackend]:
    """按 prefer（默认 jimeng → image_gen → mock）返回支持该 kind 且可用的后端链。"""
    reg = registry or DEFAULT_REGISTRY
    order = list(prefer or ["jimeng", "image_gen", "mock"])
    chain: list[GenBackend] = []
    for name in order:
        cls = reg.get(name)
        if cls is None:
            continue
        try:
            b = cls(config)
        except Exception:
            continue
        if b.supports(kind) and b.available():
            chain.append(b)
    return chain


def generate(req: GenRequest, *, config: Optional[dict] = None, prefer: Optional[list[str]] = None,
             registry: Optional[dict] = None, validate: bool = True) -> GenResult:
    """统一入口：校验请求 → 按后端链依次尝试 → 校验产出 → 返回第一个可交付结果（含 attempts 记录）。"""
    if req.template:
        req.prompt = render_prompt(req.template, **(req.template_slots or {}))
    findings = validate_request(req) if validate else []
    attempts: list[dict] = []
    if has_errors(findings):
        return GenResult(ok=False, provider="", kind=req.kind, error="；".join(f["message"] for f in findings),
                         attempts=attempts, findings=findings)
    chain = resolve_chain(req.kind, config=config, prefer=prefer, registry=registry)
    if not chain:
        return GenResult(ok=False, provider="", kind=req.kind,
                         error=f"没有可用后端（kind={req.kind}；链路 {prefer or ['jimeng', 'image_gen', 'mock']}）",
                         findings=findings)
    last: GenResult | None = None
    for b in chain:
        try:
            res = b.generate(req)
        except Exception as e:  # 后端未捕获异常不拖垮整条链
            res = GenResult(ok=False, provider=b.name, kind=req.kind, error=f"{type(e).__name__}: {e}")
        v = validate_result(res, req)
        res.findings = v
        attempts.append({"provider": b.name, "ok": bool(res.ok), "deliverable": (not has_errors(v)),
                         "error": res.error, "assets": len(res.assets or []),
                         "findings": [f["id"] for f in v]})
        if res.ok and not has_errors(v):
            res.attempts = attempts
            res.findings = findings + v
            return res
        if res.ok and res.error == "":
            res.error = "；".join(f["message"] for f in v if f["severity"] == "error")
        last = res
    res = last or GenResult(ok=False, kind=req.kind, error="所有后端失败")
    res.ok = False
    res.attempts = attempts
    res.findings = findings + (res.findings or [])
    return res


__all__ = [
    "KINDS", "GenRequest", "GenResult", "GenBackend", "OfflineMockBackend", "ImageGenBackend", "JimengCliBackend",
    "DEFAULT_REGISTRY", "PROMPT_TEMPLATES", "render_prompt", "validate_request", "validate_result",
    "has_errors", "is_deliverable", "resolve_chain", "generate",
]