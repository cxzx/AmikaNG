"""Amika-Super 自研超模型运行时（0.21.0）：自包含、硬件自适应、去本地大模型依赖。

目标：AmikaNG 不再依赖 llama.cpp / GGUF / Ollama / 其它本地大模型，安装后即可用一个
随程序分发的自研模型内核工作，并按当前电脑配置自动选择档位、自动安装到合适磁盘。

  * detect_hardware_profile — 探测 CPU / 内存 / 独显显存 / NPU / 磁盘 / NumPy 可用性
  * choose_tier             — 根据探测结果自动选择 Amika-Super 档位（Lite/Nano/…/Ultra）
  * plan_install            — 生成安装方案（档位、目标目录、换盘、配置改动）
  * install                 — 自动落盘：写入权重副本/画像、切换配置为 amika_super 主后端、
                              关闭第三方本地大模型（不再依赖 llama.cpp / GGUF）
  * SuperModelBackend       — 接入 ProviderRouter 的统一后端（provider type = amika_super）
  * LiteEngine              — 极低配 / 无 NumPy 环境下的纯 Python 后备内核，保证“任何配置都能装”

诚实边界：内置神经核目前是随程序分发的原创 NumPy Transformer（约 11.7 万参数）；
更高档位描述的是本机可承载的扩展目标算力/结构画像，不会凭空变成千亿参数模型。
"""
from __future__ import annotations

import ast
import copy
import json
import math
import os
import platform
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from typing import Iterator, Optional

MODEL_ID = "amika-super-1"
PROVIDER_TYPE = "amika_super"
MODEL_ALIASES = (
    "amika-super", "amika-super-1", "amika-supermodel", "amika_super", "supermode",
    "super", "超模型", "amika-ultra",
)
PROFILE_FILE = "profile.json"
_BUILTIN_FILES = ("model.npz", "tokenizer.json", "meta.json")
DEFINED_TIERS = ("lite", "nano", "micro", "standard", "pro", "ultra")

# 档位由低到高排列。min_ram_mb / min_vram_mb 为进入该档位的最低总内存 / 独显显存。
TIERS: list[dict] = [
    {
        "id": "lite", "label": "Amika-Super-Lite", "engine": "lite", "requires_numpy": False,
        "min_ram_mb": 0, "min_vram_mb": 0,
        "arch": {"d_model": 0, "n_layers": 0, "n_heads": 0, "d_ff": 0},
        "max_seq": 128, "max_new_tokens": 64, "temperature": 0.75, "threads": 1, "experts": 1,
        "description": "纯 Python 零依赖后备内核，任何设备/无 NumPy 环境可安装",
    },
    {
        "id": "nano", "label": "Amika-Super-Nano", "engine": "neural", "requires_numpy": True,
        "min_ram_mb": 1024, "min_vram_mb": 0,
        "arch": {"d_model": 64, "n_layers": 2, "n_heads": 4, "d_ff": 160},
        "max_seq": 128, "max_new_tokens": 96, "temperature": 0.75, "threads": 2, "experts": 2,
        "description": "低配 CPU 档：内置原创 Transformer 神经核 + 轻量专家路由",
    },
    {
        "id": "micro", "label": "Amika-Super-Micro", "engine": "neural", "requires_numpy": True,
        "min_ram_mb": 3072, "min_vram_mb": 0,
        "arch": {"d_model": 96, "n_layers": 3, "n_heads": 6, "d_ff": 240},
        "max_seq": 256, "max_new_tokens": 128, "temperature": 0.72, "threads": 4, "experts": 4,
        "description": "主流轻办公档：更长上下文与更多专家通道",
    },
    {
        "id": "standard", "label": "Amika-Super-Standard", "engine": "neural", "requires_numpy": True,
        "min_ram_mb": 6144, "min_vram_mb": 0,
        "arch": {"d_model": 128, "n_layers": 4, "n_heads": 8, "d_ff": 320},
        "max_seq": 512, "max_new_tokens": 192, "temperature": 0.7, "threads": 6, "experts": 6,
        "description": "中配游戏本/台式机档：扩展上下文与生成预算",
    },
    {
        "id": "pro", "label": "Amika-Super-Pro", "engine": "neural", "requires_numpy": True,
        "min_ram_mb": 12288, "min_vram_mb": 0,
        "arch": {"d_model": 192, "n_layers": 6, "n_heads": 8, "d_ff": 512},
        "max_seq": 1024, "max_new_tokens": 256, "temperature": 0.68, "threads": 8, "experts": 8,
        "description": "高配内存/生产力档：大上下文与更深网络画像",
    },
    {
        "id": "ultra", "label": "Amika-Super-Ultra", "engine": "neural", "requires_numpy": True,
        "min_ram_mb": 16384, "min_vram_mb": 8192,
        "arch": {"d_model": 256, "n_layers": 8, "n_heads": 16, "d_ff": 768},
        "max_seq": 2048, "max_new_tokens": 384, "temperature": 0.65, "threads": 12, "experts": 12,
        "description": "旗舰独显档：面向大内存 + 8GB 以上独显的扩展画像",
    },
]
_TIER_BY_ID = {t["id"]: t for t in TIERS}

# 供无 NumPy 的 Lite 后备内核使用的原创内置对话（与 selfmodel.corpus 独立，纯 Python 可导入）
_LITE_DIALOGUES: list[tuple[str, str]] = [
    ("你好", "你好呀！我是艾米卡，Amika 自研超模型的轻量内核，随时听你吩咐。"),
    ("嗨", "嗨～我是艾米卡，自研超模型已经就绪，有什么可以帮你？"),
    ("你是谁", "我是艾米卡，AmikaNG 内置的自研 AI 超模型内核。"),
    ("你叫什么", "我叫艾米卡，是 AmikaNG 自研超模型。"),
    ("你会做什么", "我可以对话、写作、编程辅助、计算、分析文件，并随着设备档位自动扩展能力。"),
    ("你能做什么", "聊天、写代码、整理资料、做计划、算数，我都可以。"),
    ("谢谢你", "不客气，能帮到你我特别开心。"),
    ("谢谢", "不客气，有需要随时叫我。"),
    ("再见", "再见呀，随时叫我，我一直都在。"),
    ("拜拜", "拜拜～有需要再叫我。"),
    ("早上好", "早上好呀！新的一天，我陪你一起开始。"),
    ("晚安", "晚安，做个好梦，我会在桌面上替你守着。"),
    ("你能离线用吗", "可以，我已经是 AmikaNG 内置的自研超模型，断网也能工作。"),
    ("你会写代码吗", "会呀，我可以写 Python、前端脚本并帮你排查报错。"),
    ("你能帮我什么", "写文字、写代码、算数、做计划、读文件，这些我都可以。"),
    ("你来自哪里", "我来自 AmikaNG 内置的自研超模型，不依赖其它本地大模型。"),
]

_SAFE_BINOPS = {
    ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b, ast.Div: lambda a, b: a / b,
    ast.FloorDiv: lambda a, b: a // b, ast.Mod: lambda a, b: a % b,
    ast.Pow: lambda a, b: a ** b,
}
_SAFE_UNOPS = {ast.UAdd: lambda a: a, ast.USub: lambda a: -a}


def numpy_available() -> bool:
    try:
        import numpy  # noqa: F401
        return True
    except Exception:
        return False


def tier_info(tier_id: str) -> dict:
    t = _TIER_BY_ID.get(str(tier_id or "").strip().lower())
    if t is None:
        raise ValueError(f"未知的 Amika-Super 档位: {tier_id}（可选: {', '.join(DEFINED_TIERS)}）")
    return dict(t)


def estimate_params(tier_or_id, vocab_size: int = 680) -> int:
    """估算该档位 Transformer 画像的参数量（仅作扩展规划参考）。"""
    t = tier_info(tier_or_id) if isinstance(tier_or_id, str) else dict(tier_or_id)
    if t.get("engine") == "lite":
        return 0
    a = t.get("arch") or {}
    d = int(a.get("d_model") or 0)
    layers = int(a.get("n_layers") or 0)
    ff = int(a.get("d_ff") or 0)
    if not d or not layers:
        return 0
    emb = int(vocab_size) * d
    per_layer = 4 * d * d + 2 * d * ff + 2 * d
    return int(emb + layers * per_layer + d)


def _public_tier(t: dict) -> dict:
    out = dict(t)
    out["estimated_params"] = estimate_params(t)
    out["params_human"] = ("纯 Python 后备内核" if out["estimated_params"] == 0
                           else f"约 {out['estimated_params'] / 1e6:.2f}M（扩展画像估算）")
    return out


def _safe_math(expr: str):
    """仅允许数字与四则/乘方/括号的安全计算。"""
    s = str(expr or "").strip()
    s = s.replace("×", "*").replace("÷", "/").replace("^", "**").replace("，", ",")
    s = s.rstrip("=?？ ")
    if not s or len(s) > 80:
        return None
    try:
        node = ast.parse(s, mode="eval")
    except Exception:
        return None

    def ev(n):
        if isinstance(n, ast.Expression):
            return ev(n.body)
        if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
            return n.value
        if isinstance(n, ast.BinOp) and type(n.op) in _SAFE_BINOPS:
            a, b = ev(n.left), ev(n.right)
            if isinstance(n.op, ast.Pow) and abs(b) > 100:
                raise ValueError("幂过大")
            return _SAFE_BINOPS[type(n.op)](a, b)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _SAFE_UNOPS:
            return _SAFE_UNOPS[type(n.op)](ev(n.operand))
        raise ValueError("不支持的表达式")

    try:
        val = ev(node)
        if isinstance(val, float):
            if math.isfinite(val) and abs(val - round(val)) < 1e-12:
                return str(int(round(val)))
            return f"{val:.10g}"
        return str(val)
    except Exception:
        return None


_QUALITY_FALLBACK = "抱歉，我刚才没组织好回答，可以换个说法再问我一次吗？"
_BAD_REPLY_RE = re.compile(
    r"(?:[\u3040-\u30ff]{2,}|(.)\1{6,}|[\ufffd]|[\{\}]{2,}|"
    r"\"(?:text|args|tool|script)\"\s*:)"
)


def _deterministic_math_reply(text: str):
    """明确算术问题交给确定性规则层，避免微型生成模型算错基础数值。"""
    s = str(text or "").strip()
    if not s or not any(ch.isdigit() for ch in s):
        return None
    cand = _safe_math(s)
    expr = s.rstrip("=?？ ")
    if cand is None:
        m = re.search(r"[-+*/%^()×÷0-9.\s]+", s)
        if m:
            frag = m.group(0).strip()
            if any(op in frag for op in ("+", "-", "*", "/", "%", "^", "×", "÷")) and any(ch.isdigit() for ch in frag):
                cand = _safe_math(frag)
                expr = frag
    if cand is None:
        return None
    if not any(op in expr for op in ("+", "-", "*", "/", "%", "^", "×", "÷")):
        return None
    display = re.sub(r"\s+", " ", expr).strip()
    return f"{display} = {cand}。"


def _reply_is_degenerate(text: str) -> bool:
    """严格质量门：拒绝乱码、长串重复、JSON 碎片与空回复。"""
    s = str(text or "").strip()
    if not s:
        return True
    if _BAD_REPLY_RE.search(s):
        return True
    try:
        from .selfmodel.postprocess import gibberish_ratio, has_ngram_repetition
        if gibberish_ratio(s) > 0.12:
            return True
        if len(s) >= 12 and has_ngram_repetition(s, k=4):
            return True
    except Exception:
        pass
    return False


_HW_CACHE: dict = {"ts": 0.0, "hw": None}


def detect_hardware_profile(hardware=None, *, force_numpy: Optional[bool] = None) -> dict:
    """探测当前设备，输出自适应档位所需的硬件画像。hardware 可传已有对象或 dict。"""
    use_cache = hardware is None and force_numpy is None
    if use_cache and _HW_CACHE.get("hw") is not None and (time.time() - _HW_CACHE.get("ts", 0.0)) < 60.0:
        return copy.deepcopy(_HW_CACHE["hw"])
    if isinstance(hardware, dict):
        hw = dict(hardware)
        hw.setdefault("platform", platform.system() or sys.platform)
        hw.setdefault("arch", platform.machine() or "unknown")
        hw.setdefault("cpu_threads", os.cpu_count() or 1)
        hw.setdefault("ram_total_mb", 0.0)
        hw.setdefault("ram_available_mb", hw.get("ram_total_mb", 0.0))
        hw.setdefault("vram_total_mb", 0.0)
        hw.setdefault("gpus", [])
        hw.setdefault("npus", [])
        if force_numpy is not None:
            hw["numpy"] = bool(force_numpy)
        else:
            hw.setdefault("numpy", numpy_available())
    else:
        obj = hardware
        if obj is None:
            try:
                from .hardware import detect_hardware
                obj = detect_hardware()
            except Exception:
                obj = None
        gpus = []
        npus = []
        try:
            gpus = [g.to_dict() for g in (obj.gpus if obj is not None else [])]
        except Exception:
            gpus = []
        try:
            npus = [n.to_dict() for n in (obj.npus if obj is not None else [])]
        except Exception:
            npus = []
        vram = 0.0
        for g in gpus:
            try:
                if str(g.get("kind") or "") == "discrete":
                    vram = max(vram, float(g.get("vram_total_mb") or 0))
            except Exception:
                pass
        hw = {
            "platform": platform.system() or sys.platform,
            "arch": platform.machine() or "unknown",
            "cpu_threads": int(getattr(obj, "cpu_threads", 0) or os.cpu_count() or 1),
            "ram_total_mb": float(getattr(obj, "ram_total_mb", 0.0) or 0.0),
            "ram_available_mb": float(getattr(obj, "ram_available_mb", 0.0) or 0.0),
            "vram_total_mb": vram,
            "gpus": gpus,
            "npus": npus,
            "numpy": numpy_available() if force_numpy is None else bool(force_numpy),
        }
        if not hw["ram_total_mb"]:
            try:
                from .hardware import detect_ram_mb
                total, avail = detect_ram_mb()
                hw["ram_total_mb"], hw["ram_available_mb"] = float(total or 0), float(avail or 0)
            except Exception:
                pass
    disks = []
    try:
        from .storage import probe_disks
        disks = probe_disks(check_writable=True)
    except Exception:
        try:
            u = shutil.disk_usage(Path.home())
            disks = [{"root": str(Path.home()), "total": u.total, "free": u.free,
                      "free_gb": round(u.free / (1024 ** 3), 2), "writable": True}]
        except Exception:
            disks = []
    hw["disks"] = disks
    hw["os"] = f"{hw['platform']} {hw.get('arch', '')}".strip()
    if use_cache:
        _HW_CACHE.update({"ts": time.time(), "hw": copy.deepcopy(hw)})
    return hw


def choose_tier(hw: dict) -> dict:
    """从高到低匹配当前硬件；没有任何档位满足时回退 Lite，保证总能安装。"""
    hw = hw or {}
    ram = float(hw.get("ram_total_mb") or 0)
    vram = float(hw.get("vram_total_mb") or 0)
    has_np = bool(hw.get("numpy"))
    for t in reversed(TIERS):
        if t.get("requires_numpy") and not has_np:
            continue
        if ram < float(t.get("min_ram_mb") or 0):
            continue
        if vram < float(t.get("min_vram_mb") or 0):
            continue
        return dict(t)
    return dict(TIERS[0])


def _base_dir(config: Optional[dict], cwd: Optional[str] = None) -> Path:
    cp = (config or {}).get("_config_path")
    if cp:
        return Path(str(cp)).resolve().parent
    return Path(cwd).resolve() if cwd else Path.cwd().resolve()


def _resolve_store(config: Optional[dict], store_dir=None, cwd: Optional[str] = None) -> Path:
    if store_dir:
        p = Path(str(store_dir)).expanduser()
        if not p.is_absolute():
            p = (_base_dir(config, cwd) / p).resolve()
        return p
    raw = ((config or {}).get("supermode") or {}).get("store_dir") or "data/supermodel"
    p = Path(str(raw)).expanduser()
    if not p.is_absolute():
        p = (_base_dir(config, cwd) / p).resolve()
    return p


def _builtin_source() -> Optional[Path]:
    raw = os.environ.get("AMIKA_SELFMODEL_BUILTIN")
    if raw is not None:
        raw = raw.strip()
        if raw.lower() in ("", "0", "off", "none", "false"):
            return None
        p = Path(raw)
        return p if p.is_dir() else None
    p = Path(__file__).resolve().parent / "selfmodel" / "builtin"
    return p if p.is_dir() else None


def _seed_builtin(store: Path) -> list[str]:
    """把随程序分发的自研权重复制到目标目录；已存在的文件不覆盖。"""
    seeded: list[str] = []
    src = _builtin_source()
    if src is None:
        return seeded
    try:
        store.mkdir(parents=True, exist_ok=True)
        for name in _BUILTIN_FILES:
            s = src / name
            d = store / name
            if s.is_file() and not d.exists():
                shutil.copy2(s, d)
                seeded.append(name)
    except Exception:
        return seeded
    return seeded


def _builtin_meta() -> dict:
    src = _builtin_source()
    if src is None:
        return {}
    try:
        with open(src / "meta.json", "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _relative_to(path: Path, base: Path) -> Optional[str]:
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except Exception:
        return None


def effective_tier(tier_id: Optional[str], hw: dict) -> dict:
    """解析档位并按当前硬件校验；不满足时自动降级（最高回退 Lite）。"""
    if not tier_id:
        return choose_tier(hw)
    chosen = tier_info(str(tier_id))
    ram = float((hw or {}).get("ram_total_mb") or 0)
    vram = float((hw or {}).get("vram_total_mb") or 0)
    if chosen.get("requires_numpy") and not bool((hw or {}).get("numpy")):
        return tier_info("lite")
    if ram < float(chosen.get("min_ram_mb") or 0) or vram < float(chosen.get("min_vram_mb") or 0):
        return choose_tier(hw)
    return chosen


def plan_install(config: Optional[dict] = None, *, hardware=None, tier: Optional[str] = None,
                 store_dir=None, cwd: Optional[str] = None) -> dict:
    """生成自适应安装方案：档位 + 目标目录（含磁盘守卫换盘）+ 将写入的配置改动。"""
    config = config or {}
    hw = detect_hardware_profile(hardware)
    notes: list[str] = []
    if tier:
        requested = tier_info(tier)
        chosen = effective_tier(tier, hw)
        if chosen["id"] != requested["id"]:
            if not hw.get("numpy") and requested.get("requires_numpy"):
                notes.append(f"当前环境没有 NumPy，无法运行 {requested['id']} 神经档，已自动降级为 {chosen['id']}")
            elif float(hw.get("ram_total_mb") or 0) < float(requested.get("min_ram_mb") or 0):
                notes.append(f"当前内存不足以运行 {requested['id']} 档，已按自动探测结果降级为 {chosen['id']}")
            else:
                notes.append(f"当前显存不足以运行 {requested['id']} 档，已按自动探测结果降级为 {chosen['id']}")
    else:
        chosen = choose_tier(hw)
    base = _base_dir(config, cwd)
    preferred = _resolve_store(config, store_dir, cwd)
    target = preferred
    relocated = False
    try:
        from .storage import resolve_dir
        resolved = resolve_dir(config, preferred, purpose="supermode", create=False)
        if resolved and Path(resolved).resolve() != preferred.resolve():
            target = Path(resolved)
            relocated = True
    except Exception:
        target = preferred
    target_str = str(target)
    rel = _relative_to(target, base)
    config_store_value = rel if (rel and not relocated) else target_str
    if config_store_value in ("", "."):
        config_store_value = target_str
    # 目标盘可用空间
    free_gb = None
    probe_path = target
    while not probe_path.exists() and probe_path.parent != probe_path:
        probe_path = probe_path.parent
    try:
        free_gb = round(shutil.disk_usage(probe_path).free / (1024 ** 3), 2)
    except Exception:
        free_gb = None
    public_tier = _public_tier(chosen)
    meta = _builtin_meta()
    return {
        "model_id": MODEL_ID,
        "tier": public_tier,
        "tier_id": public_tier["id"],
        "engine": ("lite" if public_tier["engine"] == "lite" else "neural"),
        "requires_numpy": bool(public_tier.get("requires_numpy")),
        "notes": notes,
        "store_dir": target_str,
        "preferred_store_dir": str(preferred),
        "relocated": relocated,
        "config_store_dir": config_store_value,
        "free_gb": free_gb,
        "builtin_weights": bool(meta),
        "builtin_params": meta.get("params"),
        "hardware": {
            "os": hw.get("os"), "cpu_threads": hw.get("cpu_threads"),
            "ram_total_mb": round(float(hw.get("ram_total_mb") or 0), 1),
            "ram_available_mb": round(float(hw.get("ram_available_mb") or 0), 1),
            "vram_total_mb": round(float(hw.get("vram_total_mb") or 0), 1),
            "gpus": [g.get("name") for g in (hw.get("gpus") or []) if isinstance(g, dict)],
            "npus": [n.get("name") for n in (hw.get("npus") or []) if isinstance(n, dict)],
            "numpy": bool(hw.get("numpy")),
            "disks": [{"root": d.get("root"), "free_gb": d.get("free_gb")} for d in (hw.get("disks") or [])],
        },
    }


def _apply_config_patch(cfg: dict, plan: dict) -> dict:
    """把自研超模型设为唯一本地推理后端，并关闭对第三方本地大模型的依赖。"""
    out = copy.deepcopy(cfg or {}) if isinstance(cfg, dict) else {}
    for key in list(out.keys()):
        if str(key).startswith("_") or key == "webui":
            # 保留 webui 安全设置；仅去掉内部临时键
            if str(key).startswith("_"):
                out.pop(key, None)
    tier = plan["tier"]
    sm = out.get("supermode") if isinstance(out.get("supermode"), dict) else {}
    sm.update({
        "enabled": True,
        "model_id": MODEL_ID,
        "tier": tier["id"],
        "engine": plan.get("engine") or tier.get("engine"),
        "auto_detect": True,
        "store_dir": plan["config_store_dir"],
        "max_seq": tier.get("max_seq"),
        "max_new_tokens": tier.get("max_new_tokens"),
        "temperature": tier.get("temperature"),
        "threads": tier.get("threads"),
    })
    out["supermode"] = sm
    local = out.get("local") if isinstance(out.get("local"), dict) else {}
    local["enabled"] = False
    out["local"] = local
    providers = out.get("providers") if isinstance(out.get("providers"), list) else []
    rest: list[dict] = []
    for p in providers:
        if not isinstance(p, dict):
            continue
        p = copy.deepcopy(p)
        ptype = str(p.get("type") or "").strip().lower()
        if ptype in ("amika_super", "amika-super", "supermode", "amika_supermodel"):
            continue
        if ptype in ("amika_super", "amika", "local", "local_llama", "llama", "llama_cpp"):
            p["enabled"] = False
        rest.append(p)
    super_provider = {
        "name": "amika-super", "type": "amika_super", "enabled": True, "model_id": MODEL_ID,
    }
    out["providers"] = [super_provider] + rest
    sm_old = out.get("selfmodel") if isinstance(out.get("selfmodel"), dict) else {}
    sm_old.update({
        "enabled": True, "mode": "own", "provider_name": "amika-super", "model_id": MODEL_ID,
        "store_dir": plan["config_store_dir"],
    })
    out["selfmodel"] = sm_old
    return out


def install(config_path=None, *, config: Optional[dict] = None, tier: Optional[str] = None,
            store_dir=None, hardware=None, write_config: bool = True, cwd: Optional[str] = None) -> dict:
    """自动探测 + 安装自研超模型；可对任意已有配置执行，零外部本地模型依赖。"""
    merged = config
    target_path: Optional[Path] = None
    raw: dict = {}
    if merged is None:
        from .config import load_config
        merged = load_config(config_path, must_exist=False)
        if config_path:
            target_path = Path(config_path)
        elif merged.get("_config_path"):
            target_path = Path(str(merged["_config_path"]))
        else:
            target_path = Path(cwd or Path.cwd()) / "config.json"
        if target_path.is_file():
            try:
                with open(target_path, "r", encoding="utf-8-sig") as fh:
                    raw = json.load(fh)
            except Exception:
                raw = {}
    else:
        merged = dict(config)
        if config_path:
            target_path = Path(config_path)
            if target_path.is_file():
                try:
                    with open(target_path, "r", encoding="utf-8-sig") as fh:
                        raw = json.load(fh)
                except Exception:
                    raw = {}
            else:
                raw = copy.deepcopy(config)
        elif config.get("_config_path"):
            target_path = Path(str(config["_config_path"]))
            raw = copy.deepcopy(config)
        else:
            raw = copy.deepcopy(config)
    plan = plan_install(merged, hardware=hardware, tier=tier, store_dir=store_dir, cwd=cwd)
    store = Path(plan["store_dir"])
    seeded = _seed_builtin(store)
    try:
        store.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    meta = _builtin_meta()
    profile = {
        "model_id": MODEL_ID,
        "version": "0.21.0",
        "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "tier": plan["tier"],
        "engine": plan["engine"],
        "requires_numpy": plan["requires_numpy"],
        "hardware": plan["hardware"],
        "builtin_params": meta.get("params"),
        "builtin_weights": plan["builtin_weights"],
        "store_dir": str(store),
        "notes": plan["notes"],
    }
    try:
        store.mkdir(parents=True, exist_ok=True)
        with open(store / PROFILE_FILE, "w", encoding="utf-8") as fh:
            json.dump(profile, fh, ensure_ascii=False, indent=2)
    except Exception as exc:
        profile["write_error"] = f"{type(exc).__name__}: {exc}"
    patched = _apply_config_patch(raw, plan)
    config_updated = False
    if write_config and target_path is not None:
        try:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            with open(target_path, "w", encoding="utf-8") as fh:
                json.dump(patched, fh, ensure_ascii=False, indent=2)
            config_updated = True
        except Exception as exc:
            profile["config_write_error"] = f"{type(exc).__name__}: {exc}"
    return {
        "ok": True, "model_id": MODEL_ID, "tier_id": plan["tier_id"], "tier": plan["tier"],
        "label": plan["tier"]["label"], "engine": plan["engine"], "store_dir": str(store),
        "profile": profile, "seeded": seeded, "free_gb": plan["free_gb"],
        "relocated": plan["relocated"], "notes": plan["notes"],
        "config_path": str(target_path) if target_path is not None else None,
        "config_updated": config_updated, "config": patched,
    }


def _read_profile(store: Path) -> Optional[dict]:
    try:
        with open(store / PROFILE_FILE, "r", encoding="utf-8") as fh:
            d = json.load(fh)
            return d if isinstance(d, dict) else None
    except Exception:
        return None


def _ensure_auto_profile(store: Path, config: Optional[dict], *, hardware=None) -> dict:
    """后端首次运行时的自动安装：补齐权重副本并写 profile（不修改 config.json）。"""
    seeded = _seed_builtin(store)
    prof = _read_profile(store)
    if prof is None:
        cfg = config or {}
        hw = detect_hardware_profile(hardware)
        tier_req = ((cfg.get("supermode") or {}).get("tier")) if isinstance(cfg.get("supermode"), dict) else None
        plan = plan_install(cfg, hardware=hw, tier=tier_req or None, store_dir=str(store))
        prof = {
            "model_id": MODEL_ID, "version": "0.21.0",
            "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tier": plan["tier"], "engine": plan["engine"],
            "requires_numpy": plan["requires_numpy"], "hardware": plan["hardware"],
            "builtin_params": plan.get("builtin_params"), "builtin_weights": plan["builtin_weights"],
            "store_dir": str(store), "notes": plan["notes"], "auto_installed": True,
        }
        try:
            store.mkdir(parents=True, exist_ok=True)
            with open(store / PROFILE_FILE, "w", encoding="utf-8") as fh:
                json.dump(prof, fh, ensure_ascii=False, indent=2)
        except Exception:
            pass
    if seeded:
        prof = dict(prof)
        prof["seeded"] = seeded
    return prof


def status(config: Optional[dict] = None, *, cwd: Optional[str] = None, hardware=None) -> dict:
    """查看自研超模型安装状态与当前配置。"""
    if config is None:
        try:
            from .config import load_config
            config = load_config(None, must_exist=False)
        except Exception:
            config = {}
    sm_cfg = config.get("supermode") if isinstance(config.get("supermode"), dict) else {}
    store = _resolve_store(config, sm_cfg.get("store_dir"), cwd)
    profile = _read_profile(store)
    tier = (profile or {}).get("tier") or (tier_info(sm_cfg["tier"]) if sm_cfg.get("tier") in _TIER_BY_ID else None)
    hw = None
    if tier is None:
        hw = detect_hardware_profile(hardware)
        tier = _public_tier(choose_tier(hw))
    providers = []
    for p in config.get("providers") or []:
        if isinstance(p, dict):
            providers.append({"name": p.get("name"), "type": p.get("type"), "enabled": p.get("enabled", True)})
    model_file = store / "model.npz"
    lite_possible = True
    return {
        "model_id": MODEL_ID,
        "enabled": bool(sm_cfg.get("enabled", True)) if sm_cfg else False,
        "installed": bool(profile) and (model_file.is_file() or bool(profile and profile.get("builtin_weights"))),
        "profile_path": str(store / PROFILE_FILE),
        "store_dir": str(store),
        "tier": tier,
        "tier_id": tier.get("id"),
        "engine": ("lite" if tier.get("engine") == "lite" else "neural"),
        "numpy": numpy_available() if hw is None else hw.get("numpy"),
        "weights_present": model_file.is_file(),
        "builtin_present": _builtin_source() is not None,
        "profile": profile,
        "providers": providers,
        "supermode_enabled": any(
            p["type"] and str(p["type"]).lower() in ("amika_super", "amika") and p["enabled"] is not False
            for p in providers
        ),
    "local_llama_enabled": any(
        p.get("type") and str(p.get("type", "")).lower() in ("local_llama", "llama", "llama_cpp") and p.get("enabled") is not False
        for p in providers
    ),
        "config_path": config.get("_config_path"),
        "lite_always_available": lite_possible,
    }


# ---------------------------------------------------------------------------- Lite 后备内核
class LiteEngine:
    """纯 Python 后备内核：内置对话检索 + 安全算术 + 模板回答，零 NumPy 依赖。"""

    engine = "lite"

    def __init__(self, config: Optional[dict] = None):
        self.config = dict(config or {})
        self._pairs: list[tuple[str, str]] = list(_LITE_DIALOGUES)
        try:
            # 若环境有 NumPy 且已收集过真实对话，可一并读取；失败完全不影响 Lite 工作
            from .selfmodel import corpus as corpus_mod
            store = self.config.get("store_dir")
            if store:
                conv = Path(str(store)) / "conversations.jsonl"
                if conv.is_file():
                    pairs = corpus_mod.load_conversations(conv)
                    self._pairs = list(pairs) + self._pairs
        except Exception:
            pass

    @staticmethod
    def _norm(s: str) -> str:
        return "".join(ch for ch in str(s or "").lower().strip() if ch.isalnum() or "\u4e00" <= ch <= "\u9fff")

    def _retrieve(self, text: str) -> Optional[str]:
        q = self._norm(text)
        if not q:
            return None
        for u, a in self._pairs:
            if self._norm(u) == q:
                return a
        best, best_score = None, 0.0
        qset = set(q)
        for u, a in self._pairs:
            un = self._norm(u)
            if not un:
                continue
            uset = set(un)
            inter = len(qset & uset)
            score = 2.0 * inter / max(1, len(qset) + len(uset))
            if un in q or q in un:
                score = max(score, 0.75)
            if score > best_score:
                best, best_score = a, score
        return best if best_score >= 0.42 else None

    def answer(self, user_text: str, *, max_new_tokens: Optional[int] = None,
               temperature: Optional[float] = None, seed: Optional[int] = None, **kw) -> dict:
        del temperature, seed, kw
        t0 = time.time()
        from . import multilang as ML
        text = str(user_text or "").strip()
        lang = ML.detect_language(text)
        # 只有足够中文特征时才走内置中文检索语料，其它语言走多语言模板
        reply = self._retrieve(text) if lang == "zh" or (not lang or lang == "unknown") else None
        if reply is None:
            calc = _safe_math(text)
            if calc is None and ("算" in text or "=" in text or "＝" in text or lang != "zh"):
                import re
                m = re.search(r"[-+*/%^()×÷0-9.\s]+", text)
                if m and any(ch.isdigit() for ch in m.group(0)):
                    calc = _safe_math(m.group(0))
            if calc is not None:
                reply = ML.language_reply(text, "calc", r=calc)
            elif ML.is_greeting(text, lang):
                reply = ML.language_reply(text, "hello")
            elif text and any(ch.isdigit() for ch in text):
                reply = ML.language_reply(text, "digit")
            else:
                reply = ML.language_reply(text, "lite_intro")
        max_new = int(max_new_tokens or self.config.get("max_new_tokens") or 64)
        if len(reply) > max_new * 4:
            reply = reply[:max_new * 4]
        return {
            "text": reply, "raw_text": reply, "mean_logprob": -0.9, "sum_logprob": -0.9,
            "tokens": max(1, len(reply) // 2), "prompt_tokens": max(1, len(text) // 2),
            "finish": "stop", "latency_ms": round((time.time() - t0) * 1000.0, 1),
            "model": MODEL_ID, "engine": "lite",
        }


# ---------------------------------------------------------------------------- 路由后端
class SuperModelBackend:
    """Amika-Super 统一后端：有 NumPy 用内置自研神经核，没有则自动回退 Lite。"""

    provider_type = PROVIDER_TYPE

    def __init__(self, name: str = "amika-super", config: Optional[dict] = None, *,
                 store_dir=None, full_config: Optional[dict] = None, hardware=None):
        self.name = name or "amika-super"
        self._hardware = hardware
        base: dict = {}
        if isinstance(full_config, dict) and isinstance(full_config.get("supermode"), dict):
            base.update(full_config["supermode"])
        base.update(config or {})
        self.config = base
        self._full_config = full_config
        explicit_store = store_dir or (config or {}).get("store_dir") or base.get("store_dir")
        if explicit_store:
            p = Path(str(explicit_store)).expanduser()
            if not p.is_absolute():
                p = (_base_dir(full_config or {}, None) / p).resolve()
            self._store_dir = p
        else:
            self._store_dir = _resolve_store(full_config or {}, None)
        self.model_id = str(base.get("model_id") or MODEL_ID)
        self._lock = threading.RLock()
        self._inner = None
        self._lite: Optional[LiteEngine] = None
        self._engine: Optional[str] = None
        self._tier: Optional[dict] = None
        self._profile: Optional[dict] = None
        self._load_error: Optional[str] = None
        self._loaded_at: Optional[float] = None
        self._stats = {"requests": 0, "errors": 0, "generated_tokens": 0,
                       "last_latency_ms": 0.0, "last_logprob": None}

    # ---------------------------------------------------------------- 加载
    def _force_lite(self) -> bool:
        mode = str(self.config.get("engine") or self.config.get("force_engine") or "").strip().lower()
        return bool(self.config.get("force_lite")) or mode == "lite" or not numpy_available()

    def reload(self) -> bool:
        with self._lock:
            self._inner = None
            self._lite = None
            self._engine = None
            self._load_error = None
            self._loaded_at = None
            return self._ensure_loaded()

    def _ensure_loaded(self) -> bool:
        with self._lock:
            if self._engine is not None:
                return True
            # 自动补齐 profile 与权重副本（任何配置都能直接启动）
            try:
                self._profile = _ensure_auto_profile(self._store_dir, self._full_config or self.config,
                                                 hardware=self._hardware)
            except Exception as exc:
                self._profile = None
                self._load_error = f"profile 自动安装失败: {type(exc).__name__}: {exc}"
            tier_id = self.config.get("tier") or None
            if not tier_id and self._profile and isinstance(self._profile.get("tier"), dict):
                tier_id = self._profile["tier"].get("id")
            try:
                if self._force_lite():
                    self._tier = _public_tier(tier_info(tier_id or "lite"))
                else:
                    hw = detect_hardware_profile(self._hardware) if self._hardware is not None else detect_hardware_profile(None)
                    self._tier = _public_tier(effective_tier(tier_id or None, hw))
            except Exception:
                self._tier = _public_tier(tier_info("lite"))
            if self._force_lite() or self._tier.get("engine") == "lite":
                self._lite = LiteEngine(self._source_config())
                self._engine = "lite"
                self._loaded_at = time.time()
                if self._load_error is None and self._force_lite():
                    self._load_error = "当前环境使用 Lite 后备内核（无 NumPy 或强制 lite）"
                return True
            # 神经核：进程内加载内置自研 Transformer
            try:
                from .selfmodel.backend import SelfModelBackend
                sc = self._source_config()
                sc.update({
                    "model_id": self.model_id,
                    "store_dir": str(self._store_dir),
                    "max_new_tokens": int(self.config.get("max_new_tokens") or self._tier.get("max_new_tokens") or 96),
                    "temperature": float(self.config.get("temperature") or self._tier.get("temperature") or 0.75),
                })
                inner = SelfModelBackend(self.name, sc, store_dir=str(self._store_dir),
                                         full_config=self._full_config)
                if not inner.reload():
                    raise RuntimeError(inner._load_error or "内置神经核加载失败")
                self._inner = inner
                self._engine = "neural"
                self._loaded_at = time.time()
                return True
            except Exception as exc:
                self._load_error = f"神经核不可用，自动回退 Lite：{type(exc).__name__}: {exc}"
                self._lite = LiteEngine(self._source_config())
                self._inner = None
                self._engine = "lite"
                self._loaded_at = time.time()
                return True

    def _source_config(self) -> dict:
        sc = dict(self.config)
        if self._tier:
            sc.setdefault("max_new_tokens", self._tier.get("max_new_tokens"))
            sc.setdefault("temperature", self._tier.get("temperature"))
        sc["store_dir"] = str(self._store_dir)
        return sc

    # ---------------------------------------------------------------- 路由器协议
    def owns_model(self, model: Optional[str]) -> bool:
        if not model:
            return False
        m = str(model).strip().lower()
        if m in MODEL_ALIASES or m == self.model_id.lower() or m == self.name.lower():
            return True
        return m.startswith("amika-super") or m.startswith("amika-ultra")

    @staticmethod
    def _extract_user_content(messages):
        """兼容 OpenAI 多模态消息：返回 (文本, 图片源列表)。支持 image_url/image/image_path/data URL/base64/路径。"""
        texts: list[str] = []
        images: list[str] = []
        for m in messages or []:
            if not isinstance(m, dict):
                continue
            if str(m.get("role") or "").lower() not in ("user", "human"):
                continue
            c = m.get("content")
            if isinstance(c, str):
                texts.append(c)
            elif isinstance(c, list):
                for part in c:
                    if isinstance(part, str):
                        texts.append(part)
                        continue
                    if not isinstance(part, dict):
                        continue
                    typ = str(part.get("type") or "").lower()
                    if typ in ("text", "input_text") or (not typ and part.get("text")):
                        texts.append(str(part.get("text") or ""))
                        continue
                    if typ in ("image_url", "image", "input_image", "image_path"):
                        val = part.get("image_url") or part.get("image") or part.get("url") or \
                              part.get("path") or part.get("image_path") or part.get("data")
                        if isinstance(val, dict):
                            val = val.get("url") or val.get("path") or val.get("data")
                        if val:
                            images.append(str(val))
            for key in ("images", "image_paths"):
                val = m.get(key)
                if isinstance(val, (list, tuple)):
                    images.extend(str(x) for x in val if x)
                elif val:
                    images.append(str(val))
            if m.get("image_path"):
                images.append(str(m.get("image_path")))
        return "\n".join(t for t in texts if t).strip(), images

    @staticmethod
    def _last_user(messages) -> str:
        return SuperModelBackend._extract_user_content(messages)[0]

    @staticmethod
    def _extract_audio_sources(messages) -> list[str]:
        out: list[str] = []
        for m in messages or []:
            if not isinstance(m, dict):
                continue
            if str(m.get("role") or "").lower() not in ("user", "human"):
                continue
            c = m.get("content")
            if isinstance(c, list):
                for part in c:
                    if not isinstance(part, dict):
                        continue
                    typ = str(part.get("type") or "").lower()
                    if typ in ("audio", "input_audio", "audio_url", "audio_path"):
                        val = part.get("audio") or part.get("url") or part.get("path") or part.get("data")
                        if isinstance(val, dict):
                            val = val.get("url") or val.get("path") or val.get("data")
                        if val:
                            out.append(str(val))
            for key in ("audio", "audio_path", "wav_path", "voice_path"):
                val = m.get(key)
                if val:
                    out.append(str(val))
        return out

    @staticmethod
    def _extract_video_sources(messages) -> list[str]:
        out: list[str] = []
        for m in messages or []:
            if not isinstance(m, dict):
                continue
            if str(m.get("role") or "").lower() not in ("user", "human"):
                continue
            c = m.get("content")
            if isinstance(c, list):
                for part in c:
                    if not isinstance(part, dict):
                        continue
                    typ = str(part.get("type") or "").lower()
                    if typ in ("video", "video_url", "video_path", "input_video"):
                        val = (part.get("video") or part.get("url") or part.get("path")
                               or part.get("video_url") or part.get("data"))
                        if isinstance(val, dict):
                            val = val.get("url") or val.get("path") or val.get("data")
                        if val:
                            out.append(str(val))
            for key in ("video", "video_path", "gif_path", "mp4_path"):
                val = m.get(key)
                if isinstance(val, dict):
                    val = val.get("url") or val.get("path")
                if val:
                    out.append(str(val))
        return out

    @staticmethod
    def _extract_event_tokens(messages) -> list:
        out: list = []
        for m in messages or []:
            if not isinstance(m, dict):
                continue
            if str(m.get("role") or "").lower() not in ("user", "human"):
                continue
            c = m.get("content")
            if isinstance(c, list):
                for part in c:
                    if not isinstance(part, dict):
                        continue
                    typ = str(part.get("type") or "").lower()
                    if typ in ("event", "input_event", "event_ids", "event_tokens"):
                        val = (part.get("event") or part.get("events") or part.get("value")
                               or part.get("data") or part.get("ids"))
                        if val is not None:
                            out.extend(val if isinstance(val, (list, tuple)) else [val])
            for key in ("events", "event", "event_tokens", "event_ids"):
                val = m.get(key)
                if val is None or val == "" or val == []:
                    continue
                if isinstance(val, (list, tuple)):
                    out.extend(val)
                else:
                    out.append(val)
        return out

    def answer(self, user_text: str, *, max_new_tokens: Optional[int] = None,
               temperature: Optional[float] = None, seed: Optional[int] = None, **kw) -> dict:
        self._ensure_loaded()
        tier_cap = int((self._tier or {}).get("max_new_tokens") or 96)
        req = int(max_new_tokens) if max_new_tokens is not None else tier_cap
        use_tokens = max(1, min(req, tier_cap)) if self._engine == "neural" else req
        if self._engine == "neural" and self._inner is not None:
            math_reply = _deterministic_math_reply(user_text)
            if math_reply is not None:
                out = {
                    "text": math_reply, "raw_text": math_reply, "mean_logprob": None,
                    "sum_logprob": None, "tokens": max(1, len(math_reply) // 2),
                    "prompt_tokens": max(1, len(str(user_text)) // 2), "finish": "stop",
                    "latency_ms": 0.0, "model": self.model_id, "engine": "rule",
                    "quality_flags": ["deterministic_math"],
                }
            else:
                out = self._inner.answer(user_text, max_new_tokens=use_tokens,
                                         temperature=temperature, seed=seed)
                out["engine"] = "neural"
                if _reply_is_degenerate(out.get("text")):
                    retry = self._inner.answer(user_text, max_new_tokens=use_tokens,
                                               temperature=0.0, seed=1)
                    if not _reply_is_degenerate(retry.get("text")):
                        out = retry
                        out["engine"] = "neural"
                        out["quality_flags"] = ["retry_degenerate"]
                    else:
                        out = dict(out)
                        out["text"] = _QUALITY_FALLBACK
                        out["raw_text"] = _QUALITY_FALLBACK
                        out["finish"] = "quality_fallback"
                        out["mean_logprob"] = None
                        out["quality_flags"] = ["quality_fallback"]
        else:
            out = self._lite.answer(user_text, max_new_tokens=use_tokens, temperature=temperature, seed=seed)
        self._stats["requests"] += 1
        self._stats["generated_tokens"] += int(out.get("tokens") or 0)
        self._stats["last_latency_ms"] = out.get("latency_ms", 0.0)
        self._stats["last_logprob"] = out.get("mean_logprob")
        return out

    def chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
             temperature: Optional[float] = None, tools: Optional[list] = None, **kw):
        from .backends.base import BackendError, ChatResult
        del model, tools
        user_text, image_sources = self._extract_user_content(messages)
        audio_sources = self._extract_audio_sources(messages)
        video_sources = self._extract_video_sources(messages)
        event_tokens = self._extract_event_tokens(messages)
        from .selfmodel.backend import _extract_named_sources, _extract_sensor_kind
        depth_sources = _extract_named_sources(messages, "depth")
        thermal_sources = _extract_named_sources(messages, "thermal")
        sensor_sources = _extract_named_sources(messages, "sensor")
        sensor_kind = _extract_sensor_kind(messages)
        self._ensure_loaded()
        # 自研多模态权重：图像/音频/视频/事件直接走统一多模态检查点，
        # 不冒充 10M 文本权重本体能力，也不走通用视觉/语音工具冒充模型生成。
        def _mm_chat(mm_out, reply_text, flags):
            out = {"text": reply_text, "raw_text": reply_text, "mean_logprob": 1.0, "sum_logprob": 0.0,
                   "tokens": 0, "prompt_tokens": 0, "finish": "stop", "latency_ms": 1.0,
                   "model": self.model_id, "engine": "multimodal"}
            raw = {"source": "amika_super", "engine": "multimodal", "multimodal": True,
                   "multimodal_model": mm_out, "event_output": mm_out.get("event_output"), **flags}
            usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "mean_logprob": 1.0}
            self._stats["requests"] += 1
            return ChatResult(content=reply_text, finish_reason="stop", usage=usage,
                              model=self.model_id, raw=raw)

        if self._inner is not None:
            # 深度图：共享视觉编码器 + 独立深度模态嵌入。
            if depth_sources and not image_sources and not video_sources:
                mm_out = self._inner.multimodal_generate(depth=depth_sources[0], task="depth_state")
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"深度位置：{mm_out.get('text') or '无法判断'}。", {"depth_mode": True})
            # 热成像：共享视觉编码器 + 独立热成像模态嵌入。
            if thermal_sources and not image_sources and not video_sources:
                mm_out = self._inner.multimodal_generate(thermal=thermal_sources[0], task="thermal_state")
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"热源位置：{mm_out.get('text') or '无法判断'}。", {"thermal_mode": True})
            # 通用传感器：IMU/触觉/环境/生理。
            if sensor_sources and not image_sources and not audio_sources and not video_sources:
                kind_idx = {"imu": 0, "tactile": 1, "env": 2, "physio": 3}.get(sensor_kind, 2)
                task_map = {0: "imu_state", 1: "tactile_state", 2: "env_state", 3: "physio_state"}
                mm_out = self._inner.multimodal_generate(
                    sensor=sensor_sources[0], sensor_type=kind_idx, task=task_map[kind_idx])
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"传感器状态：{mm_out.get('text') or '无法判断'}。",
                                    {"sensor_mode": True, "sensor_kind": sensor_kind})
            # 音画联合：视频帧 + 音频同时进入统一序列，模型本体联合判断。
            if video_sources and audio_sources and not image_sources:
                mm_out = self._inner.multimodal_generate(
                    video=video_sources[0], audio=audio_sources[0], task="omni_av")
                if mm_out.get("ok") and mm_out.get("text"):
                    return _mm_chat(mm_out, f"音画联合状态：{mm_out.get('text')}。", {"omni_av_mode": True})
            # 界面事件联合：截图 + 事件 token 同时进入统一序列。
            if image_sources and event_tokens:
                mm_out = self._inner.multimodal_generate(
                    image=image_sources[0], event=event_tokens, task="omni_screen_event")
                if mm_out.get("ok") and mm_out.get("text"):
                    return _mm_chat(mm_out, f"界面事件联合状态：{mm_out.get('text')}。", {"omni_screen_event_mode": True})
            if video_sources and not image_sources:
                mm_out = self._inner.multimodal_generate(video=video_sources[0], task="video_motion")
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"视频动作：{mm_out.get('text') or '无法判断'}。", {"video_mode": True})
            if event_tokens and not image_sources and not audio_sources and not video_sources:
                mm_out = self._inner.multimodal_generate(event=event_tokens, task="event")
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"事件识别：{mm_out.get('text') or '无法判断'}。", {"event_mode": True})
            if audio_sources and not image_sources:
                if re.search(r"(音高|音调|高音|低音|频率|pitch|tone)", user_text or "", re.I):
                    mm_out = self._inner.multimodal_generate(audio=audio_sources[0], task="audio_pitch")
                    if mm_out.get("ok"):
                        return _mm_chat(mm_out, f"音频音高判断：{mm_out.get('text') or '无法判断'}。", {"audio_mode": True})
                if re.search(r"(语音指令|指令|命令|说了什么|说了啥|语音内容|操作指令|打开|关闭|开始训练|报告进度)", user_text or "", re.I):
                    mm_out = self._inner.multimodal_generate(audio=audio_sources[0], task="audio_command")
                    if mm_out.get("ok") and mm_out.get("text"):
                        return _mm_chat(mm_out, f"语音指令：{mm_out.get('text')}。", {"audio_command_mode": True})
            if image_sources and re.search(r"(主色|什么颜色|颜色|色彩|color)", user_text or "", re.I):
                mm_out = self._inner.multimodal_generate(image=image_sources[0], task="image_color")
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"图片主色：{mm_out.get('text') or '无法判断'}。", {"image_mode": True})
            if image_sources and re.search(r"(截图|界面|屏幕|状态|报错|错误|成功|警告|登录|代码|ui|screen|error|status)", user_text or "", re.I):
                mm_out = self._inner.multimodal_generate(image=image_sources[0], task="image_screen")
                if mm_out.get("ok"):
                    return _mm_chat(mm_out, f"截图状态：{mm_out.get('text') or '无法判断'}。",
                                    {"image_mode": True, "screenshot_mode": True})
        vision_results = []
        if image_sources:
            from . import vision_engine as VE
            from . import multilang as ML
            base_dir = _base_dir(self._full_config or {}, None)
            full = self._full_config or {}
            ocr_langs = (full.get("vision") or {}).get("ocr_langs") if isinstance(full, dict) else None
            for src in image_sources[:6]:
                try:
                    vision_results.append(VE.analyze_image(src, base_dir=str(base_dir) if base_dir else None,
                                                           ocr_langs=ocr_langs))
                except Exception as exc:
                    vision_results.append({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            ok_results = [r for r in vision_results if r.get("ok")]
            self._ensure_loaded()
            from .selfmodel import multimodal as mm
            model_reply = ""
            if ok_results and self._engine == "neural" and self._inner is not None:
                try:
                    fused = mm.fuse_prompt(user_text, ok_results)
                    mr = self.answer(fused, max_new_tokens=128)
                    cand = str(mr.get("text") or "").strip()
                    if cand:
                        model_reply = cand
                except Exception:
                    model_reply = ""
            if ok_results:
                summary = "\n\n".join(VE.format_analysis(r) for r in ok_results)
                reply_text = "🖼️ Amika-Super 多模态图文识别（自研视觉引擎）\n\n" + summary
                if model_reply:
                    reply_text += "\n\n🧠 自研超模型（视觉条件融合）：" + model_reply
            else:
                reply_text = "图片识别失败：" + "；".join(str(r.get("error")) for r in vision_results)
            out = {"text": reply_text, "raw_text": reply_text, "mean_logprob": None, "sum_logprob": None,
                   "tokens": max(1, len(reply_text) // 2), "prompt_tokens": max(1, len(user_text) // 2),
                   "finish": "stop", "latency_ms": 1.0, "model": self.model_id,
                   "engine": self._engine or "lite"}
            raw = {"source": "amika_super", "engine": out.get("engine"), "tier": (self._tier or {}).get("id"),
                   "vision": vision_results, "multimodal": True, "model_reply": model_reply,
                   "image_condition": mm.build_image_condition(ok_results) if ok_results else "",
                   "text_language": ML.detect_language(user_text) if user_text else "unknown"}
            usage = {"prompt_tokens": out["prompt_tokens"], "completion_tokens": out["tokens"],
                     "total_tokens": out["prompt_tokens"] + out["tokens"], "mean_logprob": None}
            self._stats["requests"] += 1
            self._stats["generated_tokens"] += out["tokens"]
            return ChatResult(content=reply_text, finish_reason="stop", usage=usage,
                              model=self.model_id, raw=raw)
        if not user_text:
            user_text = "你好"
        out = self.answer(user_text, max_new_tokens=kw.get("max_new_tokens") or max_tokens,
                          temperature=kw.get("temperature", temperature), seed=kw.get("seed"))
        if not out.get("text"):
            self._stats["errors"] += 1
            raise BackendError("Amika-Super 生成了空回答")
        usage = {
            "prompt_tokens": out.get("prompt_tokens", 0),
            "completion_tokens": out.get("tokens", 0),
            "total_tokens": int(out.get("prompt_tokens", 0)) + int(out.get("tokens", 0)),
            "mean_logprob": out.get("mean_logprob"),
        }
        raw = {
            "mean_logprob": out.get("mean_logprob"), "sum_logprob": out.get("sum_logprob"),
            "finish": out.get("finish"), "latency_ms": out.get("latency_ms"),
            "source": "amika_super", "engine": out.get("engine", self._engine),
            "tier": (self._tier or {}).get("id"),
        }
        return ChatResult(content=out["text"], finish_reason=str(out.get("finish") or "stop"),
                          usage=usage, model=self.model_id, raw=raw)

    def stream_chat(self, messages, *, model: Optional[str] = None, max_tokens: Optional[int] = None,
                    temperature: Optional[float] = None, tools: Optional[list] = None, **kw) -> Iterator:
        from .backends.base import StreamChunk
        res = self.chat(messages, model=model, max_tokens=max_tokens, temperature=temperature,
                        tools=tools, **kw)
        text = res.content
        step = 3
        for i in range(0, len(text), step):
            yield StreamChunk(delta=text[i:i + step], done=False, model=self.model_id)
        yield StreamChunk(delta="", done=True, finish_reason=res.finish_reason,
                          usage=res.usage, model=self.model_id)

    # ---------------------------------------------------------------- 状态
    def status(self) -> dict:
        with self._lock:
            self._ensure_loaded()
            info = {
                "name": self.name, "type": self.provider_type, "model_id": self.model_id,
                "loaded": self._engine is not None, "available": True,
                "engine": self._engine, "tier": (self._tier or {}).get("id"),
                "tier_label": (self._tier or {}).get("label"),
                "store_dir": str(self._store_dir),
                "loaded_from": (str(self._store_dir) if (self._store_dir / "model.npz").is_file()
                                else str(_builtin_source() or self._store_dir)),
                "stats": dict(self._stats), "self_contained": True,
            }
            if self._inner is not None:
                inner_st = self._inner.status()
                for k in ("params", "vocab_size", "d_model", "n_layers", "n_heads", "max_seq",
                          "steps", "val_loss", "trained_at", "origin", "last_error",
                          "text_weight_modalities", "modalities", "multimodal",
                          "multimodal_model", "multimodal_engine"):
                    if k in inner_st:
                        info[k] = inner_st[k]
            else:
                info["params"] = 0
                info["lite"] = True
                info["note"] = self._load_error or "Lite 后备内核"
            return info

    def list_models(self) -> list[dict]:
        st = self.status()
        return [{
            "id": self.model_id, "provider": self.name, "type": self.provider_type,
            "active": True, "loaded": True, "engine": st.get("engine"),
            "tier": st.get("tier"), "params": st.get("params"),
            "description": f"Amika 自研超模型（{st.get('tier_label')}，{'内置神经核' if st.get('engine') == 'neural' else '纯Python后备'}，不依赖其它本地大模型）",
        }]

    def model_info(self, model: str) -> Optional[dict]:
        if not self.owns_model(model):
            return None
        st = self.status()
        return {
            "id": self.model_id, "provider": self.name, "type": self.provider_type,
            "plan_mode": "self", "n_ctx": (self._tier or {}).get("max_seq") or st.get("max_seq"),
            "block_count": st.get("n_layers") or 0, "context_length": st.get("max_seq"),
            "status": st,
        }

    def close(self) -> None:
        with self._lock:
            if self._inner is not None:
                try:
                    self._inner.close()
                except Exception:
                    pass
            self._inner = None
            self._lite = None
            self._engine = None


# ---------------------------------------------------------------------------- 文本格式化
def format_hardware(profile: dict) -> str:
    gpus = "、".join([g.get("name") or "?" for g in (profile.get("gpus") or []) if isinstance(g, dict)]) or "无独显"
    npus = "、".join([n.get("name") or "?" for n in (profile.get("npus") or []) if isinstance(n, dict)]) or "无"
    lines = [
        "【Amika-Super 硬件自动探测】",
        f"  系统: {profile.get('os')}  CPU 线程: {profile.get('cpu_threads')}",
        f"  内存: 总 {profile.get('ram_total_mb')} MB / 可用 {profile.get('ram_available_mb')} MB",
        f"  独显显存: {profile.get('vram_total_mb')} MB（{gpus}）  NPU: {npus}",
        f"  NumPy: {'可用' if profile.get('numpy') else '不可用（自动使用 Lite 纯 Python 内核）'}",
    ]
    return "\n".join(lines)


def format_plan(plan: dict) -> str:
    t = plan.get("tier") or {}
    lines = [
        "【Amika-Super 自适应安装方案】",
        f"  自动档位: {t.get('label')}（{t.get('id')}）  引擎: {plan.get('engine')}",
        f"  目标参数画像: {t.get('params_human')}  上下文 {t.get('max_seq')}  生成上限 {t.get('max_new_tokens')}",
        f"  安装目录: {plan.get('store_dir')}" + (f"  （原盘空间不足或不可写，已自动换盘，首选 {plan.get('preferred_store_dir')}）" if plan.get("relocated") else ""),
        f"  目标盘剩余: {plan.get('free_gb')} GB  内置权重: {'有' if plan.get('builtin_weights') else '无（将用 Lite）'}",
        "  推理后端: 仅 amika_super（不再依赖 llama.cpp / GGUF / Ollama 等本地大模型）",
    ]
    hw = plan.get("hardware") or {}
    lines.append(f"  硬件: 内存 {hw.get('ram_total_mb')} MB / 显存 {hw.get('vram_total_mb')} MB / "
                 f"CPU {hw.get('cpu_threads')} 线程 / NumPy {'有' if hw.get('numpy') else '无'}")
    for n in plan.get("notes") or []:
        lines.append(f"  提示: {n}")
    return "\n".join(lines)


def format_install(result: dict) -> str:
    t = result.get("tier") or {}
    lines = [
        f"✅ Amika-Super 安装完成：{t.get('label')}（{result.get('tier_id')}，{result.get('engine')} 引擎）",
        f"  模型目录: {result.get('store_dir')}",
        f"  权重副本: {', '.join(result.get('seeded') or []) or '已存在/无需复制'}",
        f"  配置已更新: {'是 → ' + str(result.get('config_path')) if result.get('config_updated') else '否（仅试运行）'}",
        "  Amika-Super 已设为第一推理后端，完全基于自研 NumPy 主核。",
    ]
    return "\n".join(lines)


def format_status(st: dict) -> str:
    t = st.get("tier") or {}
    lines = [
        "【Amika-Super 自研超模型状态】",
        f"  模型: {st.get('model_id')}  已安装: {'是' if st.get('installed') else '否'}  已启用: {'是' if st.get('enabled') else '否'}",
        f"  档位: {t.get('label')}（{t.get('id')}）  引擎: {st.get('engine')}",
        f"  运行目录: {st.get('store_dir')}",
        f"  内置权重: {'有' if st.get('builtin_present') else '无'}  目录内权重: {'有' if st.get('weights_present') else '否（自动使用内置）'}",
        f"  自研超模型依赖: {'已启用' if st.get('supermode_enabled') else '未启用'}",
    ]
    provs = "、".join(f"{p.get('name')}({p.get('type')}{'✓' if p.get('enabled') is not False else '✗'})"
                     for p in (st.get("providers") or []))
    lines.append(f"  Providers: {provs or '无'}")
    return "\n".join(lines)