"""Amika NumPy 主核统一工具箱注册表。

目标：工程内每一个 ``amika_ng`` Python 模块都明确归口到两层之一：
- ``selfmodel_core``：``amika_ng.selfmodel.*`` 自研 NumPy 主核模块；
- ``selfmodel_toolbox``：其余应用/适配/界面/平台模块，统一由本工具箱登记、分类、懒加载与调用。

注册表不强行导入全部模块（避免可选依赖或启动开销），只做静态发现和覆盖率校验；
需要具体能力时通过 ``load()`` / ``call()`` 懒加载。
"""
from __future__ import annotations

import importlib
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Iterable, Optional

TOOLBOX_ID = "amika-selfmodel-numpy-v1"
CORE_LANE = "selfmodel_core"
TOOLBOX_LANE = "selfmodel_toolbox"


def _package_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _classify(parts: tuple[str, ...]) -> tuple[str, str]:
    """返回 (lane, category)。parts 为相对 ``amika_ng`` 的路径分段（不含 .py）。"""
    if parts and parts[0] == "selfmodel":
        return CORE_LANE, "selfmodel_core"
    head = parts[0] if parts else ""
    if len(parts) > 1 and head in {"backends", "interpret", "research", "integrations"}:
        return TOOLBOX_LANE, head
    name = parts[-1]

    groups = {
        "entry_cli": {"__init__", "__main__", "cli", "cli_deploy", "selfmodel_toolbox_cli", "frontier_api"},
        "orchestration": {"agent", "superbody", "supermode", "router", "planner",
                          "selfchat", "gateway", "selfiterate", "deepthink", "selfcode", "coding_skills"},
        "ui_companion": {"webui", "desktop_ui", "tray", "settings_ui", "pet_app", "pet_assistant", "pet_chat",
                         "live2d", "live2d_3d", "live2d_gl", "crossui", "presence_cast",
                         "digitalhuman", "design_studio", "cad_viewer", "inkos_story"},
        "media_voice_vision": {"image_gen", "selfmedia", "attachments", "voice_studio", "voicebank",
                               "tts_fusion", "selfvoice", "vision", "vision_engine", "frontier_artist",
                               "digitalhuman_toolbox", "dh_live", "dh_depth"},
        "knowledge_language": {"booklib", "latex_engine", "multilang", "lingua_boost", "longdoc",
                               "frontier_agents", "frontier_office", "frontier_studio", "selfinput"},
        "system_platform": {"bootstrap", "deploy", "hardware", "gpu_policy", "npu", "platforms", "localapps",
                            "selfmaint", "selfmigrate", "selfwin", "nativeio", "hostguard", "survival",
                            "syscontrol", "rescue", "superrescue", "autorepair", "service", "storage",
                            "tuning", "compat", "config", "i18n", "selfnative", "selfmodel_toolbox"},
        "productivity_business": {"business", "business_proactive", "maker", "plugin_hub", "smarthome",
                                  "dh_fusion", "sand3d", "supertrain", "selfmodel_toolbox_cli"},
        "writing_design_experts": {"humanize_toolbox", "design_taste_toolbox", "industry_experts"},
    }
    for category, names in groups.items():
        if name in names:
            return TOOLBOX_LANE, category
    return TOOLBOX_LANE, "application"


CATEGORY_LABELS = {
    "selfmodel_core": "NumPy 自研主核（模型/训练/多模态/媒体/感官/记忆/统计/工具箱）",
    "entry_cli": "入口与命令行",
    "orchestration": "智能体编排/路由/规划/代码与自迭代",
    "ui_companion": "界面/桌宠/虚拟形象/创作工作室",
    "media_voice_vision": "图像/媒体/语音/视觉适配",
    "knowledge_language": "知识库/文档/语言/前沿办公",
    "system_platform": "系统/硬件/平台/自维护/存储/Windows 兼容",
    "productivity_business": "商业/制造/智能家居/插件/自动化",
    "writing_design_experts": "写作自然度/设计审美/全球行业专家工具箱",
    "backends": "外部模型与 API 后端适配",
    "interpret": "同传/会议/采集/识别/合成编排",
    "research": "学术/科研/统计应用层",
    "integrations": "第三方集成",
    "application": "其他应用模块",
}


def discover_modules() -> dict[str, dict[str, Any]]:
    """静态发现 ``amika_ng`` 下全部 .py 模块并返回注册表（不导入模块代码）。"""
    root = _package_root()
    registry: dict[str, dict[str, Any]] = {}
    for path in sorted(root.rglob("*.py")):
        rel = path.relative_to(root)
        if any(part == "__pycache__" for part in rel.parts):
            continue
        parts = rel.with_suffix("").parts
        if parts[-1] == "__init__":
            mod_parts = ("amika_ng",) + parts[:-1]
        else:
            mod_parts = ("amika_ng",) + parts
        module_name = ".".join(mod_parts)
        lane, category = _classify(parts)
        try:
            lines = sum(1 for _ in path.open("r", encoding="utf-8", errors="ignore"))
        except OSError:
            lines = 0
        registry[module_name] = {
            "lane": lane,
            "category": category,
            "file": str(rel).replace("\\", "/"),
            "lines": lines,
        }
    return registry


def numpy_usage_report(registry: Optional[dict[str, dict[str, Any]]] = None) -> dict[str, Any]:
    """统计主核模块对自研 NumPy / ndarray 的直接使用情况。"""
    reg = registry if registry is not None else discover_modules()
    root = _package_root()
    core = [(name, meta) for name, meta in reg.items() if meta["lane"] == CORE_LANE]
    direct_numpy, ndarray_used = [], []
    for name, meta in core:
        path = root / meta["file"]
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        if "import numpy" in text or "np." in text:
            direct_numpy.append(name)
        if "ndarray" in text or "np." in text or "np.array" in text:
            ndarray_used.append(name)
    total = len(core)
    return {
        "core_modules": total,
        "direct_numpy_modules": len(direct_numpy),
        "ndarray_modules": len(ndarray_used),
        "direct_numpy_ratio": round(len(direct_numpy) / total, 6) if total else 1.0,
        "ndarray_ratio": round(len(ndarray_used) / total, 6) if total else 1.0,
    }


def to_ndarray(value: Any, dtype: Optional[str] = None) -> Any:
    """统一把工具箱输入转换为工程私有 NumPy ndarray。"""
    import numpy as np
    return np.asarray(value, dtype=dtype)


def summary(registry: Optional[dict[str, dict[str, Any]]] = None) -> dict[str, Any]:
    """返回全工程模块归口统计与覆盖率。"""
    reg = registry if registry is not None else discover_modules()
    lanes = Counter(v["lane"] for v in reg.values())
    cats = Counter(v["category"] for v in reg.values())
    unclassified = [name for name, meta in reg.items()
                    if meta.get("lane") not in (CORE_LANE, TOOLBOX_LANE) or not meta.get("category")]
    total = len(reg)
    classified = total - len(unclassified)
    return {
        "toolbox": TOOLBOX_ID,
        "total_modules": total,
        "core_modules": lanes.get(CORE_LANE, 0),
        "toolbox_modules": lanes.get(TOOLBOX_LANE, 0),
        "classified_modules": classified,
        "coverage": round(classified / total, 6) if total else 1.0,
        "unclassified": unclassified,
        "numpy_usage": numpy_usage_report(reg),
        "categories": {k: {"count": v, "label": CATEGORY_LABELS.get(k, k)} for k, v in sorted(cats.items())},
    }


def list_modules(category: Optional[str] = None, lane: Optional[str] = None) -> list[dict[str, Any]]:
    reg = discover_modules()
    out = []
    for name, meta in sorted(reg.items()):
        if category and meta["category"] != category:
            continue
        if lane and meta["lane"] != lane:
            continue
        out.append({"module": name, **meta})
    return out


def get_module_info(name: str) -> Optional[dict[str, Any]]:
    reg = discover_modules()
    candidates = [name, f"amika_ng.{name}", f"amika_ng.selfmodel.{name}"]
    for candidate in candidates:
        if candidate in reg:
            return {"module": candidate, **reg[candidate]}
    return None


def load(name: str) -> Any:
    """按注册表懒加载模块（接受 ``amika_ng.x`` 或相对简称 ``x``）。"""
    info = get_module_info(name)
    if info is None:
        raise KeyError(f"未在主核工具箱登记的模块: {name}")
    return importlib.import_module(info["module"])


def call(name: str, attr: str, *args: Any, **kwargs: Any) -> Any:
    """懒加载模块并调用其可调用属性。"""
    mod = load(name)
    fn = getattr(mod, attr)
    if not callable(fn):
        raise TypeError(f"{name}.{attr} 不是可调用对象")
    return fn(*args, **kwargs)


def names_in_category(category: str) -> list[str]:
    return [m["module"] for m in list_modules(category=category)]


def categories() -> dict[str, str]:
    return dict(CATEGORY_LABELS)


def __getattr__(name: str) -> Any:
    """把登记模块暴露为工具箱属性，例如 ``toolbox.agent`` / ``toolbox.ears``。"""
    if name.startswith("_"):
        raise AttributeError(name)
    try:
        return load(name)
    except KeyError as exc:
        raise AttributeError(name) from exc


def verify_coverage() -> dict[str, Any]:
    s = summary()
    s["ok"] = not s["unclassified"] and s["total_modules"] == s["classified_modules"]
    return s