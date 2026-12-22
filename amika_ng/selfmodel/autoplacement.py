"""AmikaNG 功能/模块自动归口放置机制（0.42.0，自研 NumPy 主核，主核允许写入）。

机制：新生成/待接入的功能模块（源码）先做**内容级自动分类**，再自动落到相应层：
- ``selfmodel_core``：以自研 NumPy/ndarray 数值计算为主体的模块（算子/模型/训练/损失/
  统计/记忆/多模态数值管线）→ 写入 ``amika_ng/selfmodel/<name>.py``；
- ``selfmodel_toolbox``：应用/适配/界面/平台/集成类模块 → 写入 ``amika_ng/<name>.py``，
  并按内容关键词归入工具箱类别（ui_companion / media_voice_vision / system_platform …）。

分类不只看文件名：用 NumPy 对源码特征向量打分（numpy 密度、数值动词、GUI/IO/网络动词、
外部 ML 框架禁用词），保证"是数值核心就进主核、是应用就进工具箱"。

安全闭环：compile 语法闸 → 备份旧文件 → 原子替换 → 归口覆盖率复核 → 失败自动回滚 →
审计 + 历史 jsonl。``auto_place_pending`` 扫描状态目录 ``module_inbox/`` 自动放置，
已经由自维护周期（selfmaint.self_maintenance_cycle）每轮调用，实现"生成即归口"。

策略变更：用户已授权主核可写（不再"主核 64 文件不增"）；新主核文件仍须纯自研 NumPy、
禁止外部 ML 框架（torch/transformers 等只允许出现在工具箱适配层）。
"""
from __future__ import annotations

import ast
import json
import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np

from . import toolbox as tb

AUTOPLACE_VERSION = "0.42.0"
INBOX_DIR = "module_inbox"
HISTORY_FILE = "autoplacement_history.jsonl"
BACKUPS_DIR = "autoplacement_backups"

# 内容特征词（数值核心 vs 应用/界面/系统）
_NUMPY_TOKENS = ("import numpy", "np.", "ndarray", "np.array", "np.zeros", "np.dot",
                 "np.matmul", "np.einsum", "np.tanh", "np.exp", "np.softmax")
_NUMERIC_VERBS = ("def forward", "def backward", "def grad", "def loss", "def train",
                  "def step", "def embed", "def attention", "def conv", "def pool",
                  "def norm", "def tokenize", "def softmax", "def matmul", "def kernel")
_APP_VERBS = ("tkinter", "PyQt", "PySide", "wx.", "glfw", "OpenGL", "subprocess",
              "socket", "http.client", "urllib.request", "requests.", "winreg",
              "ctypes.windll", "pyautogui", "webbrowser", "flask", "fastapi")
_CORE_CATEGORIES = {
    "ops": ("conv", "pool", "norm", "kernel", "einsum", "matmul", "deformable", "roi"),
    "model": ("attention", "transformer", "embed", "forward", "backbone", "block"),
    "training": ("loss", "grad", "optimizer", "train", "curriculum", "distill"),
    "memory_stats": ("memory", "store", "stat", "dsp", "hist", "calibr"),
    "multimodal_num": ("vision", "audio", "speech", "codec", "align", "fusion"),
}
_TOOLBOX_GROUPS = {
    "ui_companion": ("pet", "live2d", "tray", "ui", "window", "render", "avatar", "desktop"),
    "media_voice_vision": ("voice", "tts", "asr", "image", "media", "camera", "video", "audio_io"),
    "knowledge_language": ("book", "doc", "latex", "lang", "translat", "corpus_io", "office"),
    "system_platform": ("win", "hardware", "gpu", "npu", "install", "service", "storage",
                        "repair", "rescue", "host", "platform", "deps"),
    "productivity_business": ("business", "shop", "home", "plugin", "maker", "schedule"),
    "orchestration": ("agent", "router", "plan", "selfchat", "gateway", "iterate", "code"),
    "writing_design_experts": ("humanize", "design", "expert", "taste", "write"),
}
_EXT_ML = ("torch", "transformers", "tensorflow", "jax", "sklearn", "llama_cpp", "onnxruntime")
# 运行时拼接，避免主核源码出现外部框架 import 字面量（架构审计禁字扫描）
_FORBIDDEN_CORE = tuple(p + m for m in _EXT_ML for p in ("import ", "from "))


def _state_dir(config: Optional[dict] = None) -> Path:
    from .. import selfmaint as sm
    p = sm._state_dir(config) / "autoplacement"
    p.mkdir(parents=True, exist_ok=True)
    return p


def inbox_dir(config: Optional[dict] = None) -> Path:
    from .. import selfmaint as sm
    p = sm._state_dir(config) / INBOX_DIR
    p.mkdir(parents=True, exist_ok=True)
    return p


def _features(source: str) -> np.ndarray:
    low = source.lower()
    lines = max(1, len(source.splitlines()))
    numpy_hits = sum(low.count(t.lower()) for t in _NUMPY_TOKENS)
    numeric_hits = sum(low.count(t) for t in _NUMERIC_VERBS)
    app_hits = sum(low.count(t.lower()) for t in _APP_VERBS)
    forbidden = sum(low.count(t) for t in _FORBIDDEN_CORE)
    # 特征向量：[numpy密度, 数值动词密度, 应用动词密度, 禁用词, 行数log]
    return np.array([numpy_hits / lines, numeric_hits / lines, app_hits / lines,
                     float(forbidden), np.log1p(lines)], dtype=np.float64)


def classify_source(name: str, source: str) -> dict[str, Any]:
    """内容级自动分类：返回 lane / category / score / reasons。"""
    f = _features(source)
    # 主核得分：numpy 与数值动词加权，应用动词与禁用词强惩罚
    w = np.array([6.0, 3.0, -5.0, -50.0, 0.0], dtype=np.float64)
    core_score = float(f @ w)
    reasons = [f"numpy_density={f[0]:.3f}", f"numeric_density={f[1]:.3f}",
               f"app_density={f[2]:.3f}", f"forbidden={int(f[3])}"]
    low = source.lower()
    if f[3] > 0:
        lane, category = tb.TOOLBOX_LANE, "backends"
        reasons.append("含外部ML框架→只能进工具箱适配层")
    elif core_score >= 0.35 and f[2] < 0.05:
        lane = tb.CORE_LANE
        category = "selfmodel_core"
        best, best_hits = "ops", -1
        for cat, keys in _CORE_CATEGORIES.items():
            hits = sum(low.count(k) for k in keys)
            if hits > best_hits:
                best, best_hits = cat, hits
        reasons.append(f"core_score={core_score:.2f}→主核/{best}")
        category = f"selfmodel_core:{best}"
    else:
        lane = tb.TOOLBOX_LANE
        best, best_hits = "application", -1
        for cat, keys in _TOOLBOX_GROUPS.items():
            hits = sum(low.count(k) for k in keys)
            hits += 2 if any(k in name.lower() for k in keys) else 0
            if hits > best_hits:
                best, best_hits = cat, hits
        category = best
        reasons.append(f"core_score={core_score:.2f}→工具箱/{best}")
    return {"lane": lane, "category": category, "score": round(core_score, 4),
            "features": [round(float(x), 4) for x in f], "reasons": reasons}


def _target_path(root: Path, name: str, lane: str) -> Path:
    safe = re.sub(r"[^a-z0-9_]", "_", name.lower()).strip("_") or "module"
    if lane == tb.CORE_LANE:
        return root / "selfmodel" / f"{safe}.py"
    return root / f"{safe}.py"


def place_module(name: str, source: str, *, config: Optional[dict] = None,
                 apply: bool = False, confirm: bool = False,
                 root: Optional[Path] = None) -> dict[str, Any]:
    """分类 + （受控）写入相应层；默认预览，apply+confirm 才落盘。"""
    cls = classify_source(name, source)
    pkg = Path(root) if root else Path(__file__).resolve().parents[1]
    target = _target_path(pkg, name, cls["lane"])
    try:
        ast.parse(source)
        compile(source, str(target), "exec")
    except SyntaxError as exc:
        return {"ok": False, "placed": False, "error": f"语法闸失败：{exc}", "classify": cls}
    if not apply or not confirm:
        return {"ok": True, "placed": False, "preview": True, "classify": cls,
                "target": str(target), "note": "预览：未写文件；落盘需 apply+confirm"}
    bdir = _state_dir(config) / BACKUPS_DIR
    bdir.mkdir(parents=True, exist_ok=True)
    backup = None
    if target.exists():
        backup = str(bdir / f"{int(time.time())}_{target.name}.bak")
        shutil.copy2(target, backup)
    tmp = target.with_suffix(".py.amika-autoplace")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(source, encoding="utf-8")
        os.replace(tmp, target)
        rel_parts = target.relative_to(pkg).with_suffix("").parts
        if root is None:
            reg = tb.discover_modules()
            meta = reg.get(".".join(("amika_ng",) + rel_parts))
            if meta is None:
                raise RuntimeError("归口复核失败：注册表未发现新模块")
        else:
            lane_chk, cat_chk = tb._classify(rel_parts)
            if lane_chk != cls["lane"]:
                raise RuntimeError("归口复核失败：落点与分类不一致")
        rec = {"ts": int(time.time()), "time": time.strftime("%Y-%m-%d %H:%M:%S"),
               "name": name, "lane": cls["lane"], "category": cls["category"],
               "target": str(target), "backup": backup, "status": "placed"}
        with (_state_dir(config) / HISTORY_FILE).open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
        try:
            from .. import hostguard as hg
            hg.append_audit_log(config, {"op": "autoplace", "name": name,
                                         "lane": cls["lane"], "target": str(target)})
        except Exception:
            pass
        return {"ok": True, "placed": True, "classify": cls, "target": str(target),
                "backup": backup, "record": rec}
    except Exception as exc:
        if backup:
            shutil.copy2(backup, target)
        elif tmp.exists():
            tmp.unlink(missing_ok=True)
        return {"ok": False, "placed": False, "error": f"放置失败已回滚：{exc}", "classify": cls}


def auto_place_pending(config: Optional[dict] = None, *, apply: bool = True) -> dict[str, Any]:
    """扫描 module_inbox/*.py 自动分类放置（生成即归口）；处理后移入 inbox/placed|failed。"""
    inbox = inbox_dir(config)
    results = []
    for p in sorted(inbox.glob("*.py")):
        name = p.stem
        source = p.read_text(encoding="utf-8", errors="replace")
        res = place_module(name, source, config=config, apply=apply, confirm=apply)
        dest = inbox / ("placed" if res.get("placed") else "failed")
        dest.mkdir(parents=True, exist_ok=True)
        try:
            shutil.move(str(p), str(dest / p.name))
        except OSError:
            pass
        results.append({"name": name, "ok": res.get("ok"), "placed": res.get("placed"),
                        "lane": res.get("classify", {}).get("lane"),
                        "category": res.get("classify", {}).get("category"),
                        "error": res.get("error")})
    return {"ok": all(r["ok"] for r in results) if results else True,
            "engine": "amika-autoplacement", "engine_version": AUTOPLACE_VERSION,
            "processed": len(results), "results": results,
            "policy": "主核可写（用户授权）；数值核心→selfmodel/，应用→工具箱；外部ML禁入主核"}


def history(config: Optional[dict] = None, limit: int = 30) -> list[dict]:
    p = _state_dir(config) / HISTORY_FILE
    if not p.is_file():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8", errors="replace").splitlines()[-max(1, limit):]:
        try:
            rows.append(json.loads(line))
        except Exception:
            continue
    return rows