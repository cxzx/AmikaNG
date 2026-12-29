"""Amika-Super 超级多模态统一层（0.26.0）：大脑 · 感官 · 记忆 · 语音 · 身体。

把原本分散的能力收敛到同一个编排对象 `SuperMultimodal`：
  * 大脑：Amika-Super 自研超模型（supermode.enabled 时默认直接作为大脑）；
  * 视觉：摄像头 / 屏幕 / 图片 → 自研视觉引擎（vision_engine）→ `[图像:...]` 条件 token → 超模型；
  * 长期记忆：MemoryStore 召回 + 对话落库；
  * 语音：自研 ASR（AmikaSpeechAsr）优先转写、自研 TTS（speech_pro / SelfSpeechTts）优先合成，
    自研 ASR 结果为空/乱码时回退随包 Whisper 运行时（如实标注 backend/fallback）；
  * 回复质量门：大脑输出退化/中文混西里尔乱码直接回退自研拟人聊天器；通顺度（自研字级
    二元组统计，语料仅本仓自采）显著差于聊天器候选时相对回退，回退均如实标注 source/fallback；
  * 身体：Live2D / 3D 龙女（表情、动作、口型、状态）由超模型编排层驱动；
  * 实时互动：listen_once / start_realtime 循环支持“听 → 识别 → 思考 → 说 → 身体反馈”。

边界：自研 ASR/TTS 仍是小语料原型，不宣称“听懂所有语言/真人级”；回退链路与引擎来源会在
每次返回中如实标注。
"""
from __future__ import annotations
from . import selfwin

import json
import math
import os
import re
import threading
import time
import wave
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_SUPERBODY_CONFIG = {
    "enabled": True,
    "brain": "self",                 # 自研超模型唯一大脑（兼容注入 brain= 以供测试/嵌入）
    "asr_backend": "self",           # 自研 ASR 优先后端
    "asr_fallback": True,            # 自研 ASR 空/退化结果时回退随包 Whisper 运行时（如实标注 backend）
    "chat_fallback": True,           # 大脑回复退化（空/纯符号/单字重复/乱码）时回退自研拟人聊天器
    "chat_casual_selfchat": True,    # 闲聊快路径（仅 anthropomorphic=False 时生效：人格/情绪追踪须走大脑）；超模型处理开放/认知任务
    "chat_fluency_gate": True,       # 通顺度门：自研字级二元组统计，显著差于聊天器候选才回退
    "chat_fluency_floor": -6.5,      # 低于此分才进入相对比较（正常口语实测多在 -4.5 ~ -7.2）
    "chat_fluency_margin": 1.5,      # 比聊天器候选低超过此差值才回退；OOV/重复词/低覆盖用 0 边际
    "chat_fluency_coverage": 0.4,    # 二元组覆盖率低于此值视为可疑（乱码实测 ≤0.364，正常句 ≥0.444）
    "chat_fluency_corpus": [
        "data/supermodel/web_corpus/web_pairs.jsonl",
        "data/supermodel/conversations.jsonl",
    ],
    "asr_model_dir": "data/speech_multi/pro_asr",
    "tts_backend": "self",           # 自研 TTS 唯一后端
    "tts_voice": "longnv",
    "audio_dir": "data/superbody/audio",
    "frame_dir": "data/superbody/frames",
    "camera_enabled": True,
    "memory_enabled": True,
    "memory_top_k": 4,
    "remember_messages": True,
    "body_enabled": True,
    "auto_emotion": True,
    "realtime_seconds": 5.0,
    "auto_tools": True,              # 超模型输出 JSON 工具调用时自动调度能力中枢
    "tool_rounds": 1,                # 工具结果回注超模型的最大轮数
    "allow_dangerous_auto": False,   # 高危能力仍需宿主显式确认，不允许模型自行确认
    "control_tokens": True,          # 允许超模型输出 [情绪/表情/动作/视线:...] 直接驱动身体
    "inject_protocol": True,         # 在系统提示里注入控制/工具协议
    "vad_enabled": True,             # 实时语音端点检测：静音段不送 ASR，截取有效语音段
    "vad_threshold": 0.012,
    "vad_min_speech_ms": 250,
    "vad_min_silence_ms": 350,
    "low_spec": "auto",              # auto/on/off：低配模式（<4GB 内存自动启用）压缩缓存、减少常驻
    "low_spec_ram_gb": 4.0,
    "compress_artifacts": False,     # 生成画面/截图落盘后自动转 AMSC1（低配模式自动开启）
    "artifact_min_bytes": 2048,
    "compact_on_close": False,       # 退出时自动压缩旧缓存/产物
}

CONTROL_PROTOCOL = (
    "\n【超级多模态控制协议】你可以直接输出身体控制 token 驱动龙女身体："
    "[情绪:happy|sad|angry|surprised|thinking|neutral]、[动作:nod|shake|wave|think|look|...]、"
    "[视线:left|right|up|down|center]；需要调用本机能力时单独输出 JSON："
    '{"tool":"能力名","args":{...}}（例如 business.calc / vision.camera / doc.make / sys.volume）。'
    "不需要时不要输出这些标记；高风险操作必须等待用户确认。"
)

DEFAULT_PERSONA = (
    "你是艾米卡（Amika），Amika-Super 自研超模型的具身助手：超级模型是你的大脑，"
    "龙女 Live2D/3D 形象是你的身体。请用自然、简短的口语回答，可结合长期记忆与看到的画面。"
)

# 回复/ASR 质量门纯函数已抽离至 reply_quality（架构审查 ADR-002）。
# 此处 re-export：保持既有调用兼容，并保留测试对 superbody 模块属性的 mock 接缝。
from .reply_quality import (  # noqa: F401
    _degenerate_text, _asr_text_usable, _HAN_RUN, _CYRILLIC, _FLUENCY_CACHE,
    DEFAULT_FLUENCY_CORPUS, _load_fluency_model, _fluency_score, _bigram_coverage,
)


_EMOTION_RULES: list[tuple[re.Pattern, str]] = [
    (re.compile(r"(哈哈|太棒了|太好了|恭喜|开心|高兴|喜欢|成功)"), "happy"),
    (re.compile(r"(抱歉|难过|遗憾|失败|糟糕|伤心|对不起)"), "sad"),
    (re.compile(r"(生气|讨厌|愤怒|别烦)"), "angry"),
    (re.compile(r"(哇|竟然|没想到|惊讶|吃惊)"), "surprised"),
    (re.compile(r"(想想|思考|分析|为什么|让我想想)"), "thinking"),
]


class SuperBodyError(Exception):
    pass


def superbody_cfg(config: Optional[dict]) -> dict:
    cfg = dict(DEFAULT_SUPERBODY_CONFIG)
    raw = (config or {}).get("superbody") if isinstance(config, dict) else None
    if isinstance(raw, dict):
        cfg.update({k: v for k, v in raw.items() if v is not None})
    return cfg


def _base_dir(config: Optional[dict]) -> Optional[Path]:
    if isinstance(config, dict) and config.get("_config_path"):
        try:
            return Path(str(config["_config_path"])).expanduser().resolve().parent
        except Exception:
            return None
    return None


def _resolve(config: Optional[dict], value: str | os.PathLike) -> Path:
    p = Path(str(value)).expanduser()
    if p.is_absolute():
        return p
    try:
        from .config import resolve_config_path
        return resolve_config_path(config or {}, p)
    except Exception:
        return (Path.cwd() / p).resolve()


class SuperMultimodal:
    """超级多模态统一编排器：大脑-身体闭环。"""

    VERSION = "0.33.0-superbody"
    name = "Amika-Super-Multimodal"

    def __init__(self, config: Optional[dict] = None, *, assistant=None, companion=None,
                 brain=None, brain_provider: Optional[Callable[[], Any]] = None,
                 router=None, vision=None, memory=None, asr=None, tts=None,
                 recorder: Optional[Callable[[Optional[float]], str | os.PathLike]] = None):
        self.config = config or {}
        self.assistant = assistant
        self._companion = companion
        self._brain = brain
        self._brain_provider = brain_provider
        self._vision = vision
        self._memory = memory
        self._asr = asr
        self._tts = tts
        self._recorder = recorder
        self._hub = None
        self._low_spec_cache: Optional[dict] = None
        self._owns_brain = False
        self._owns_memory = False
        self._loaded_asr = None
        self._loaded_tts = None
        self._last_perception: Optional[dict] = None
        self._persona_engine = None
        self._multimodal_bridge = None
        self._multimodal_bridge_error = ""
        self._turns: list[tuple[str, str]] = []
        self._lock = threading.RLock()
        self._tts_stop = threading.Event()
        self._realtime_thread: Optional[threading.Thread] = None
        self._realtime_stop = threading.Event()
        self._realtime_stats = {"turns": 0, "errors": 0, "last_text": "", "last_reply": "", "started_at": None}
        self.last_error = ""

    # ------------------------------------------------------------------ 配置/组件
    @property
    def persona_engine(self):
        """自研 NumPy 人格/情绪引擎（懒加载，跨轮保留情绪与关系状态）。"""
        if self._persona_engine is None:
            from .selfmodel.persona import PersonaEngine
            cfg = self.cfg
            state_file = str(cfg.get("persona_state_file") or "").strip()
            if state_file:
                self._persona_engine = PersonaEngine.load_json(
                    state_file, fallback_persona=cfg.get("persona") or "amika")
            else:
                self._persona_engine = PersonaEngine(
                    cfg.get("persona") or "amika",
                    auto_emotion=bool(cfg.get("auto_emotion", True)),
                    decay=float(cfg.get("emotion_decay", 0.82) or 0.82),
                )
        return self._persona_engine

    def _save_persona_state(self) -> None:
        path = str(self.cfg.get("persona_state_file") or "").strip()
        if not path:
            return
        try:
            self.persona_engine.save_json(path)
        except Exception as exc:
            self.last_error = f"persona_persist: {type(exc).__name__}: {exc}"

    def set_persona(self, persona_id: str) -> dict:
        st = self.persona_engine.set_persona(persona_id)
        self._save_persona_state()
        return st

    def persona_status(self) -> dict:
        return self.persona_engine.status()

    @property
    def multimodal_bridge(self):
        """多模态桥接适配器（按配置 ``multimodal_bridge.checkpoint`` 懒加载）。"""
        if self._multimodal_bridge is None and not self._multimodal_bridge_error:
            try:
                from .selfmodel.multimodal_bridge import load_bridge_from_config
                bridge = load_bridge_from_config(self.config if isinstance(self.config, dict) else {})
                if bridge is None and isinstance(self.cfg, dict) and self.cfg is not self.config:
                    bridge = load_bridge_from_config(self.cfg)
                self._multimodal_bridge = bridge
            except Exception as exc:
                self._multimodal_bridge_error = f"{type(exc).__name__}: {exc}"
        return self._multimodal_bridge

    def multimodal_status(self) -> dict:
        bridge = self.multimodal_bridge
        if bridge is None:
            return {"available": False, "loaded": False,
                    "reason": self._multimodal_bridge_error or "未配置 multimodal_bridge.checkpoint"}
        return bridge.status()

    def multimodal_generate(self, prompt_ids, *, image=None, audio=None,
                            max_new_tokens: int = 16, temperature: float = 0.0,
                            top_k: Optional[int] = None, seed: Optional[int] = None) -> dict:
        """经多模态桥接器做图像/音频条件生成；未配置检查点时报错而不是静默退化。"""
        bridge = self.multimodal_bridge
        if bridge is None:
            raise RuntimeError(self._multimodal_bridge_error or
                               "多模态桥接器未配置：请设置 multimodal_bridge.checkpoint")
        out = bridge.generate(prompt_ids, image=image, audio=audio,
                              max_new_tokens=max_new_tokens, temperature=temperature,
                              top_k=top_k, seed=seed)
        return {"ids": out.tolist() if hasattr(out, "tolist") else list(out),
                "shape": list(out.shape) if hasattr(out, "shape") else []}

    @property
    def cfg(self) -> dict:
        return superbody_cfg(self.config)

    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled", True))

    @property
    def dispatcher(self):
        """全模块能力中枢（统一调度所有模块，供超模型 JSON 工具调用 / CLI / 助手使用）。"""
        if self._hub is None:
            from .selfmodel.capabilities import CapabilityDispatcher
            self._hub = CapabilityDispatcher(self.config, superbody=self)
        return self._hub

    @property
    def hub(self):
        return self.dispatcher

    def invoke_capability(self, name: str, args: Optional[dict] = None, *, confirm: bool = False,
                          allow_dangerous: bool = False) -> dict:
        return self.dispatcher.invoke(name, args, confirm=confirm, allow_dangerous=allow_dangerous)

    # ------------------------------------------------------------------ 低配模式 / 自研超级压缩
    @staticmethod
    def _total_ram_gb() -> Optional[float]:
        try:
            if os.name == "nt":
                import ctypes

                class _MEMSTAT(ctypes.Structure):
                    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

                st = _MEMSTAT()
                st.dwLength = ctypes.sizeof(_MEMSTAT)
                if selfwin.d("kernel32").GlobalMemoryStatusEx(ctypes.byref(st)):
                    return round(float(st.ullTotalPhys) / (1024 ** 3), 2)
            else:
                return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3), 2)
        except Exception:
            return None
        return None

    def low_spec_profile(self) -> dict:
        """低配模式画像：自动检测内存；启用后压缩产物、减少常驻/检索量，但全部能力仍可调用。"""
        if self._low_spec_cache is not None:
            return dict(self._low_spec_cache)
        cfg = self.cfg
        raw = cfg.get("low_spec", "auto")
        mode = str(raw).strip().lower()
        env = str(os.environ.get("AMIKA_LOW_SPEC") or "").strip().lower()
        ram = self._total_ram_gb()
        threshold = float(cfg.get("low_spec_ram_gb") or 4.0)
        reason = ""
        if env in ("1", "true", "on", "yes"):
            active, reason = True, "env:AMIKA_LOW_SPEC"
        elif mode in ("on", "true", "1", "yes", "force"):
            active, reason = True, "config:low_spec=on"
        elif mode in ("off", "false", "0", "no"):
            active, reason = False, "config:low_spec=off"
        elif ram is not None and ram < threshold:
            active, reason = True, f"auto:ram<{threshold}GB"
        else:
            active, reason = False, "auto:not_needed"
        prof = {
            "ok": True, "active": active, "reason": reason, "ram_gb": ram,
            "threshold_gb": threshold, "mode": raw,
            "settings": {
                "compress_artifacts": bool(active or cfg.get("compress_artifacts", False)),
                "artifact_min_bytes": int(cfg.get("artifact_min_bytes") or 2048),
                "memory_top_k": min(int(cfg.get("memory_top_k") or 4), 2) if active
                else int(cfg.get("memory_top_k") or 4),
                "tool_result_chars": 2000 if active else 4000,
                "compact_suffixes": [".bmp", ".wav", ".jsonl", ".log", ".tmp"],
                "all_capabilities_available": True,
            },
            "boundary": "低配模式会自动调整缓存压缩、记忆召回数量与工具回注长度以节省空间/降低占用；能力清单不减少，压缩为无损 AMSC1，需要时解压恢复",
        }
        self._low_spec_cache = dict(prof)
        return prof

    def _should_compress_artifacts(self) -> bool:
        return bool(self.cfg.get("compress_artifacts", False) or self.low_spec_profile().get("active"))

    def _compress_artifact(self, path: str | os.PathLike) -> dict:
        """把生成的临时画面无损压成 .amsc；失败则保留原文件。"""
        p = Path(str(path))
        if not p.is_file() or p.name.lower().endswith(".amsc"):
            return {"compressed": False, "path": str(p)}
        if p.stat().st_size < int(self.cfg.get("artifact_min_bytes") or 2048):
            return {"compressed": False, "path": str(p)}
        try:
            from . import supercompress as sc
            rec = sc.compress_file(p, str(p) + ".amsc", remove_original=True, verify=True)
            return {"compressed": True, "path": rec["dst"], "original_path": str(p),
                    "original_size": rec["original_size"], "compressed_size": rec["compressed_size"]}
        except Exception as exc:
            self.last_error = f"compress_artifact: {type(exc).__name__}: {exc}"
            return {"compressed": False, "path": str(p), "error": self.last_error}

    def compact_storage(self, *, directories: Optional[list[str]] = None, dry_run: bool = False,
                        older_than_s: float = 0.0, min_bytes: Optional[int] = None,
                        suffix: Optional[tuple[str, ...]] = None, remove_original: bool = True) -> dict:
        """扫描桌宠缓存/帧/音频/日志，无损压成 AMSC1；校验通过才删除原文件。"""
        from . import supercompress as sc
        dirs = list(directories) if directories else [
            _resolve(self.config, self.cfg.get("frame_dir") or "data/superbody/frames"),
            _resolve(self.config, self.cfg.get("audio_dir") or "data/superbody/audio"),
        ]
        sufs = suffix or (".bmp", ".wav", ".jsonl", ".log", ".tmp")
        mb = int(min_bytes if min_bytes is not None else (self.cfg.get("artifact_min_bytes") or 2048))
        aggregate = {"ok": True, "files": 0, "original_size": 0, "compressed_size": 0,
                     "saved_bytes": 0, "skipped": 0, "dry_run": dry_run, "dirs": []}
        for d in dirs:
            r = sc.compact_directory(d, suffix=sufs, min_bytes=mb, older_than_s=older_than_s,
                                     remove_original=remove_original, dry_run=dry_run)
            aggregate["dirs"].append({"dir": str(d), "files": r.get("files", 0),
                                      "saved_bytes": r.get("saved_bytes", 0),
                                      "skipped": r.get("skipped", 0)})
            for k in ("files", "original_size", "compressed_size", "saved_bytes", "skipped"):
                aggregate[k] += int(r.get(k) or 0)
        aggregate["ratio"] = round(aggregate["compressed_size"] / aggregate["original_size"], 4) \
            if aggregate["original_size"] else 0.0
        return aggregate

    def storage_status(self) -> dict:
        dirs = {
            "frames": _resolve(self.config, self.cfg.get("frame_dir") or "data/superbody/frames"),
            "audio": _resolve(self.config, self.cfg.get("audio_dir") or "data/superbody/audio"),
        }
        info = {}
        for name, d in dirs.items():
            files = [p for p in d.rglob("*") if p.is_file()] if d.is_dir() else []
            info[name] = {"dir": str(d), "files": len(files),
                          "size_bytes": sum(p.stat().st_size for p in files),
                          "amsc_files": sum(1 for p in files if p.name.lower().endswith(".amsc"))}
        return {"low_spec": self.low_spec_profile(), "dirs": info,
                "compress_artifacts": bool(self._should_compress_artifacts())}

    @property
    def companion(self):
        if self._companion is not None:
            return self._companion
        if self.assistant is not None:
            return getattr(self.assistant, "companion", None)
        return None

    @companion.setter
    def companion(self, value):
        self._companion = value

    @property
    def memory(self):
        if not self.cfg.get("memory_enabled", True):
            return None
        if self._memory is None:
            if self.assistant is not None and getattr(self.assistant, "_memory", None) is not None:
                self._memory = self.assistant._memory
            elif self.assistant is not None:
                try:
                    self._memory = self.assistant.memory
                except Exception as exc:
                    self.last_error = f"memory: {type(exc).__name__}: {exc}"
            else:
                try:
                    from .config import resolve_config_path
                    from .selfmodel.memory_store import MemoryStore
                    raw = str((self.config.get("memory") or {}).get("db_path") or "data/amika_ng.db")
                    db = _resolve(self.config, raw)
                    db.parent.mkdir(parents=True, exist_ok=True)
                    self._memory = MemoryStore(str(db))
                    self._owns_memory = True
                except Exception as exc:
                    self.last_error = f"memory: {type(exc).__name__}: {exc}"
        return self._memory

    @property
    def vision(self):
        if self._vision is None:
            from .vision import VisionModule
            self._vision = VisionModule(self.config)
        return self._vision

    def resolve_brain(self):
        """解析大脑：显式注入 > 自研 Amika-Super；不再回退本地大模型/路由。"""
        if self._brain is not None:
            return self._brain
        if self._brain_provider is not None:
            try:
                b = self._brain_provider()
                if b is not None:
                    self._brain = b
                    return b
            except Exception as exc:
                self.last_error = f"brain_provider: {type(exc).__name__}: {exc}"
        try:
            from .supermode import SuperModelBackend
            sm = self.config.get("supermode") if isinstance(self.config, dict) else None
            self._brain = SuperModelBackend("amika-super", dict(sm) if isinstance(sm, dict) else {},
                                            full_config=self.config)
            self._owns_brain = True
            return self._brain
        except Exception as exc:
            self.last_error = f"supermodel: {type(exc).__name__}: {exc}"
        return None

    # ------------------------------------------------------------------ 感官：摄像头/屏幕/图片
    @staticmethod
    def _analysis_description(res: dict) -> str:
        if not isinstance(res, dict) or not res.get("ok"):
            return "画面识别失败：" + str((res or {}).get("error") or "unknown")
        desc = str(res.get("description") or "").strip()
        if desc:
            return desc
        try:
            from .selfmodel import multimodal as mm
            return mm.describe_condition(
                str(res.get("classification") or "photo"), lang="zh",
                lines=int(res.get("text_lines") or 0), width=int(res.get("width") or 0),
                height=int(res.get("height") or 0), scripts=list(res.get("text_scripts") or []),
                ocr_text=str(res.get("ocr_text") or ""), colors=list(res.get("dominant_colors") or []))
        except Exception:
            return str(res.get("classification") or "画面")

    def _analyze_path(self, path: str | os.PathLike) -> tuple[dict, str, str]:
        from . import vision_engine as ve
        from .selfmodel import multimodal as mm
        base = _base_dir(self.config)
        try:
            res = ve.analyze_image(str(path), base_dir=str(base) if base else None)
        except Exception as exc:
            res = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
        condition = mm.analysis_to_condition(res) if res.get("ok") else ""
        desc = self._analysis_description(res)
        return res, condition, desc

    def perceive(self, *, camera: bool = False, screen: bool = False,
                 image_path: Optional[str | os.PathLike] = None) -> dict:
        """采集并理解一帧画面，返回视觉分析 + 图像条件 token。"""
        src = "image" if image_path else ("camera" if camera else ("screen" if screen else ""))
        if not src:
            return {"ok": False, "error": "未指定感知来源（camera/screen/image_path）", "source": ""}
        out: dict[str, Any] = {"ok": False, "source": src, "path": None, "width": 0, "height": 0,
                               "analysis": None, "condition": "", "description": "", "frame": None}
        try:
            if src in ("camera", "screen"):
                if src == "camera" and not self.cfg.get("camera_enabled", True):
                    return {"ok": False, "source": src, "error": "摄像头视觉已在 superbody 配置中关闭"}
                vm = self.vision
                frame = vm.grab_camera() if src == "camera" else vm.grab_screen()
                out["frame"] = frame
                out["width"] = int(getattr(frame, "width", 0) or 0)
                out["height"] = int(getattr(frame, "height", 0) or 0)
                fdir = _resolve(self.config, self.cfg.get("frame_dir") or "data/superbody/frames")
                fdir.mkdir(parents=True, exist_ok=True)
                path = fdir / f"{src}_{int(time.time() * 1000)}.bmp"
                frame.save_bmp(path)
                out["path"] = str(path)
                res, cond, desc = self._analyze_path(path)
                if not res.get("ok"):
                    # 视觉引擎失败时退回 VisionModule 描述，至少保留可读文本
                    try:
                        fallback = vm.describe(frame, source=src)
                        desc = str((fallback or {}).get("text") or desc).strip() or desc
                    except Exception:
                        pass
                out["analysis"] = res
                out["condition"] = cond
                out["description"] = desc
                out["ok"] = bool(res.get("ok") or desc)
                if not out["ok"]:
                    out["error"] = str(res.get("error") or "无法理解画面")
                elif self._should_compress_artifacts():
                    rec = self._compress_artifact(path)
                    if rec.get("compressed"):
                        out["original_path"] = rec.get("original_path")
                        out["storage_path"] = rec.get("path")
                        out["path"] = rec.get("path")
                        out["compressed"] = True
                        out["saved_bytes"] = max(0, int(rec.get("original_size") or 0) - int(rec.get("compressed_size") or 0))
            else:
                p = Path(str(image_path)).expanduser()
                if not p.is_file():
                    alt = _resolve(self.config, p)
                    p = alt if alt.is_file() else p
                if not p.is_file():
                    return {"ok": False, "source": src, "path": str(p), "error": f"图片不存在：{p}"}
                res, cond, desc = self._analyze_path(p)
                out["path"] = str(p)
                out["width"] = int(res.get("width") or 0)
                out["height"] = int(res.get("height") or 0)
                out["analysis"] = res
                out["condition"] = cond
                out["description"] = desc
                out["ok"] = bool(res.get("ok"))
                if not out["ok"]:
                    out["error"] = str(res.get("error") or "图片识别失败")
        except Exception as exc:
            out["ok"] = False
            out["error"] = f"{type(exc).__name__}: {exc}"
        self._last_perception = out
        return out

    # ------------------------------------------------------------------ 记忆
    def recall(self, query: str, *, k: Optional[int] = None) -> list[dict]:
        mem = self.memory
        if mem is None:
            return []
        q = str(query or "").strip()
        if not q:
            return []
        try:
            hits = mem.search(q, k=int(k or self.cfg.get("memory_top_k") or 4))
            if self.low_spec_profile().get("active") and not k:
                hits = (hits or [])[:2]
            return [h for h in (hits or []) if isinstance(h, dict)]
        except Exception as exc:
            self.last_error = f"recall: {type(exc).__name__}: {exc}"
            return []

    def remember(self, content: str, *, title: str = "", kind: str = "note",
                 source: str = "superbody", tags: Any = None) -> dict:
        t = str(content or "").strip()
        if not t:
            return {"ok": False, "error": "要记住的内容为空"}
        mem = self.memory
        if mem is None:
            return {"ok": False, "error": "长期记忆未启用"}
        try:
            rid = mem.add_memory(t, title=title or t[:24], kind=kind, source=source, tags=tags)
            return {"ok": True, "id": rid, "content": t}
        except Exception as exc:
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    def _persist_turn(self, user_text: str, reply: str, *, meta: Optional[dict] = None) -> None:
        mem = self.memory
        if mem is None or not hasattr(mem, "add_message"):
            return
        try:
            mem.add_message("user", user_text, {"source": "superbody", **(meta or {})})
            mem.add_message("assistant", reply, {"source": "superbody", **(meta or {})})
        except TypeError:
            try:
                mem.add_message("user", user_text)
                mem.add_message("assistant", reply)
            except Exception:
                pass
        except Exception as exc:
            self.last_error = f"persist: {type(exc).__name__}: {exc}"

    def _memory_lines(self, hits: list[dict]) -> list[str]:
        lines: list[str] = []
        for h in hits or []:
            c = str(h.get("content") or h.get("text") or "").strip()
            if c:
                lines.append(c[:180])
        return lines

    # ------------------------------------------------------------------ 大脑
    def _call_brain(self, messages: list[dict], *, max_tokens: int, temperature: float):
        backend = self.resolve_brain()
        if backend is None:
            raise SuperBodyError("没有可用的超模型/大脑后端")
        return backend.chat(messages, max_tokens=max_tokens, temperature=temperature)

    def chat(self, text: str = "", *, perception: Optional[dict] = None,
             image_path: Optional[str | os.PathLike] = None, camera: bool = False, screen: bool = False,
             persona: Optional[str] = None, history: Optional[list] = None,
             max_tokens: int = 512, temperature: float = 0.7,
             use_memory: bool = True, persist: Optional[bool] = None, speak: bool = False,
             context: str = "", lang: Optional[str] = None, react: Optional[bool] = None,
             human: Optional[bool] = None) -> dict:
        """统一入口：视觉条件 + 长期记忆 + 对话历史 → 超模型 → 记忆落库/身体反馈/语音。"""
        raw_query = str(text or "").strip()
        perc = perception
        if perc is None and (image_path or camera or screen):
            perc = self.perceive(camera=camera, screen=screen, image_path=image_path)
        perception_ok = bool(isinstance(perc, dict) and perc.get("ok"))
        recall_query = raw_query
        if not recall_query and perception_ok:
            recall_query = str(perc.get("description") or "刚才看到的画面")
        hits = self.recall(recall_query) if (use_memory and self.cfg.get("memory_enabled", True)) else []
        mem_lines = self._memory_lines(hits)

        prompt = raw_query
        if not prompt:
            prompt = "请根据你刚才看到的画面，用简短口语描述一下。" if perception_ok else "你好"
        if perception_ok:
            try:
                from .selfmodel import multimodal as mm
                prompt = mm.fuse_prompt(prompt, [perc.get("analysis") or {"ok": False, "error": "no analysis"}])
            except Exception:
                cond = str(perc.get("condition") or "").strip()
                if cond:
                    prompt = f"{cond} 用户:{prompt}"
        if context:
            prompt = f"{prompt}\n[附件/上下文]\n{str(context).strip()}"
        if mem_lines:
            prompt = f"{prompt}\n（可参考的长期记忆：{'；'.join(mem_lines[:4])}）"

        human_on = bool((human is None and self.cfg.get("human_chat", True)) or human is True)
        use_persona = bool(self.cfg.get("anthropomorphic", True))
        if persona:
            sys_text = str(persona)
            if use_persona:
                try:
                    st0 = self.persona_engine.status()
                    sys_text += (f"\n[当前情绪：{st0['label']}（{st0['emotion']}），"
                                 f"关系亲近度 {st0['relationship']['warmth']:.2f}]")
                except Exception:
                    pass
        elif use_persona:
            try:
                sys_text = self.persona_engine.system_prompt(human_chat=human_on)
            except Exception:
                sys_text = DEFAULT_PERSONA
        else:
            sys_text = DEFAULT_PERSONA
        if human_on:
            try:
                from .selfchat import HUMAN_STYLE_PROMPT
                if HUMAN_STYLE_PROMPT not in sys_text:
                    sys_text += HUMAN_STYLE_PROMPT
            except Exception:
                pass
        if self.cfg.get("inject_protocol", True) and (self.cfg.get("control_tokens", True) or self.cfg.get("auto_tools", True)):
            sys_text += CONTROL_PROTOCOL
        msgs: list[dict] = [{"role": "system", "content": sys_text}]
        hist = history if history is not None else self._turns
        for item in list(hist or [])[-24:]:
            if isinstance(item, dict):
                role, content = str(item.get("role") or "user"), str(item.get("content") or "")
            elif isinstance(item, (tuple, list)) and len(item) >= 2:
                role, content = str(item[0]), str(item[1])
            else:
                continue
            if role and content:
                msgs.append({"role": role, "content": content})
        msgs.append({"role": "user", "content": prompt})

        from .selfmodel.capabilities import parse_control_tokens, parse_tool_calls

        # 0) 闲聊快路径：仅 anthropomorphic=False（无人格/情绪追踪契约）时，明确匹配的闲聊意图
        #    直接走自研拟人聊天器，确定通顺、零推理延迟；有人格追踪或开放/认知任务仍走大脑+质量门。
        casual_res = None
        if (self.cfg.get("chat_casual_selfchat", True) and raw_query and not perception_ok
                and not (image_path or camera or screen) and not context
                and not bool(self.cfg.get("anthropomorphic", True))
                and str(lang or "zh").lower().startswith("zh")):
            try:
                from .selfchat import HumanLikeChat
                cr = HumanLikeChat().reply(raw_query, lang=lang, use_brain=False)
                if (cr.get("ok") and str(cr.get("intent") or "") not in ("", "open", "chat", "silence")
                        and not _degenerate_text(cr.get("text") or "")):
                    from .backends.base import ChatResult
                    casual_res = ChatResult(content=str(cr["text"]).strip(), model="amika-selfchat",
                                            raw={"source": "selfchat_casual", "intent": cr.get("intent")})
            except Exception as exc:
                self.last_error = f"chat_casual: {type(exc).__name__}: {exc}"

        t0 = time.time()
        res = casual_res
        if res is None:
            try:
                res = self._call_brain(msgs, max_tokens=int(max_tokens), temperature=float(temperature))
            except Exception as exc:
                self.last_error = f"chat: {type(exc).__name__}: {exc}"
                return {"ok": False, "kind": "chat", "text": f"出了点小问题：{type(exc).__name__}: {exc}",
                        "error": self.last_error, "multimodal": perception_ok}
        reply_raw = str(getattr(res, "content", "") or "").strip() or "（模型没有返回内容）"
        raw = getattr(res, "raw", None) or {}
        source = str(raw.get("source") or "amika_super")
        model = str(getattr(res, "model", "") or "")

        # 1) 解析超模型原生控制 token / JSON 工具调用
        cleaned, tool_calls = parse_tool_calls(reply_raw)
        cleaned, controls = parse_control_tokens(cleaned)
        requested_calls = list(tool_calls)
        tool_results: list[dict] = []
        tool_rounds_used = 0
        if tool_calls and self.cfg.get("auto_tools", True):
            rounds = max(1, min(3, int(self.cfg.get("tool_rounds") or 1)))
            cur_calls, cur_text = tool_calls, cleaned
            for _ in range(rounds):
                if not cur_calls:
                    break
                batch = []
                for call in cur_calls[:6]:
                    nm = str(call.get("tool") or "").strip()
                    ag = call.get("args") if isinstance(call.get("args"), dict) else {}
                    # 自动工具永不自带高危授权：高危能力只会返回 needs_confirm
                    batch.append(self.hub.invoke(nm, ag, confirm=False, allow_dangerous=False))
                tool_results.extend(batch)
                tool_rounds_used += 1
                result_text = json.dumps(batch, ensure_ascii=False, default=str)[:int(self.low_spec_profile()["settings"]["tool_result_chars"])]
                follow = ("以上工具已经执行，结果如下（JSON）：\n" + result_text +
                          "\n请根据工具结果用简短口语直接回答用户；如果还需操作可继续输出一个 JSON 工具调用，否则不要再输出工具 JSON。")
                msgs2 = list(msgs) + [
                    {"role": "assistant", "content": cur_text or "（调用工具）"},
                    {"role": "user", "content": follow},
                ]
                try:
                    res2 = self._call_brain(msgs2, max_tokens=int(max_tokens), temperature=float(temperature))
                except Exception as exc:
                    self.last_error = f"tool_followup: {type(exc).__name__}: {exc}"
                    break
                reply2 = str(getattr(res2, "content", "") or "").strip()
                raw2 = getattr(res2, "raw", None) or {}
                if raw2.get("source") or getattr(res2, "model", ""):
                    raw = raw2 or raw
                    source = str(raw2.get("source") or source)
                    model = str(getattr(res2, "model", "") or model)
                c2, calls2 = parse_tool_calls(reply2)
                c2, ctrl2 = parse_control_tokens(c2)
                controls.update(ctrl2)
                if c2:
                    cur_text = c2
                if not calls2 or not c2:
                    if c2:
                        cur_text = c2
                    cur_calls = []
                    break
                cur_text = c2
                cur_calls = calls2
            if cur_text:
                cleaned = cur_text
        reply = cleaned
        if not reply:
            if tool_results:
                names = "、".join(str(r.get("capability") or "?") for r in tool_results)
                reply = f"已调用能力：{names}。结果：{json.dumps(tool_results, ensure_ascii=False, default=str)[:800]}"
            else:
                reply = reply_raw

        # 0.5) 回复质量门：退化/中文混西里尔乱码 → 直接回退；通顺度显著差于自研聊天器候选 → 相对回退
        fallback_used = False
        if self.cfg.get("chat_fallback", True):
            mode = None
            if _degenerate_text(reply):
                mode = "hard"
            elif str(lang or "zh").lower().startswith("zh") and not tool_results:
                # 中文回复结构硬信号：协议括号泄漏 / 汉字占比过低 / 汉混西里尔 = 乱码
                # 工具结果回注的事实性回复不参与统计门（数字/专有名词会误伤覆盖率）
                nonspace = re.sub(r"\s+", "", reply)
                han_n = len(re.findall(r"[\u4e00-\u9fff]", reply))
                if re.search(r"[{}\[\]]", reply):
                    mode = "hard"
                elif len(nonspace) >= 6 and han_n / len(nonspace) < 0.5:
                    mode = "hard"
                elif han_n and _CYRILLIC.search(reply):
                    mode = "hard"
            sb = None
            model = None
            oov = False
            rep = False
            low_cov = False
            # 非相邻重复二元组（如"保留你保留"）= 解码退化信号；相邻重叠（"考虑考虑"）是合法动词重叠
            runs = _HAN_RUN.findall(reply)
            if 4 <= sum(len(r) for r in runs) <= 20:
                for run in runs:
                    bgs = [a + b for a, b in zip(run, run[1:])]
                    seen: dict = {}
                    for i, bg in enumerate(bgs):
                        if bg in seen and i - seen[bg] >= 3:
                            rep = True
                        seen.setdefault(bg, i)
            if mode is None and self.cfg.get("chat_fluency_gate", True) and not tool_results:
                paths = [_resolve(self.config, p) for p in
                         (self.cfg.get("chat_fluency_corpus") or DEFAULT_FLUENCY_CORPUS)]
                model = _load_fluency_model(paths)
                sb = _fluency_score(reply, model)
                if model:
                    uni = model[1]
                    oov = any("\u4e00" <= c <= "\u9fff" and c not in uni for c in reply)
                    cov = _bigram_coverage(reply, model)
                    low_cov = (cov is not None and cov < float(self.cfg.get("chat_fluency_coverage", 0.4))
                               and len(re.findall(r"[0-9]", reply)) < 2)  # 数字事实回复不疑覆盖率
                if sb is not None and (sb < float(self.cfg.get("chat_fluency_floor", -6.5))
                                       or oov or rep or low_cov):
                    mode = "relative"
            if mode is not None:
                try:
                    from .selfchat import HumanLikeChat
                    fb = HumanLikeChat().reply(raw_query or prompt, use_brain=False)
                    fb_text = str(fb.get("text") or "").strip()
                    accept = bool(fb.get("ok")) and not _degenerate_text(fb_text)
                    if accept and mode == "relative":
                        sf = _fluency_score(fb_text, model)
                        margin = 0.0 if (oov or rep or low_cov) else float(self.cfg.get("chat_fluency_margin", 1.5))
                        accept = (sf is None) or (sb < sf - margin)
                    if accept:
                        reply = fb_text
                        source = "selfchat_fallback"
                        fallback_used = True
                except Exception as exc:
                    self.last_error = f"chat_fallback: {type(exc).__name__}: {exc}"

        if not persist:
            persist = bool(self.cfg.get("remember_messages", True)) and use_memory
        if persist:
            self._persist_turn(raw_query or prompt, reply,
                               meta={"model": model, "source": source, "multimodal": perception_ok,
                                     "tools": len(tool_results),
                                     "perception_source": (perc or {}).get("source") if perception_ok else ""})
        if history is None:
            self._turns.append(("user", raw_query or prompt))
            self._turns.append(("assistant", reply))
            self._turns = self._turns[-48:]

        # 1.5) 拟人化：每轮后更新人格情绪状态（供下一轮提示与身体表情使用）
        persona_state = None
        if self.cfg.get("anthropomorphic", True):
            try:
                persona_state = self.persona_engine.observe_turn(raw_query or prompt, reply)
                self._save_persona_state()
            except Exception as exc:
                self.last_error = f"persona: {type(exc).__name__}: {exc}"

        # 2) 身体反馈：优先采用模型直接输出的控制 token，否则回退到关键词情绪规则
        body_applied = None
        if controls and self.cfg.get("control_tokens", True):
            ctrl_applied = self.perform(
                state=controls.get("state"),
                expression=controls.get("expression") or controls.get("emotion"),
                action=controls.get("action"), gaze=controls.get("gaze"))
            body_applied = {"emotion": controls.get("emotion") or controls.get("expression"),
                            "control_tokens": controls, "applied": ctrl_applied,
                            "body_present": self.companion is not None}
        elif react if react is not None else self.cfg.get("auto_emotion", True):
            body_applied = self.react(reply)
        out = {
            "ok": True, "kind": "chat", "text": reply, "model": model, "source": source, "raw": raw,
            "human": bool((human is None and self.cfg.get("human_chat", True)) or human is True),
            "multimodal": perception_ok, "modalities": ["text"] + (["image_condition"] if perception_ok else []),
            "perception": perc if (perc is not None) else None,
            "image_condition": (perc or {}).get("condition", "") if perception_ok else "",
            "memory_hits": [{"content": h.get("content") or h.get("text") or "", "id": h.get("id")}
                            for h in hits],
            "latency_ms": round((time.time() - t0) * 1000.0, 1),
            "engine": "amika-super",
            "fallback": fallback_used,
        }
        if requested_calls:
            out["tool_calls"] = requested_calls
            out["tool_results"] = tool_results
            out["tool_rounds"] = tool_rounds_used
        if controls:
            out["control_tokens"] = controls
        if body_applied is not None:
            out["body"] = body_applied
        if persona_state is not None:
            out["persona"] = persona_state
        if speak:
            out["speech"] = self.say(reply, lang=lang)
        return out

    def look(self, question: Optional[str] = None, *, source: str = "screen", speak: bool = False,
             max_tokens: int = 256, temperature: float = 0.6, history: Optional[list] = None,
             lang: Optional[str] = None) -> dict:
        """让超模型通过摄像头或屏幕“看外面”，再回答问题。"""
        src = str(source or "screen").lower()
        is_cam = src in ("camera", "cam", "摄像头")
        label = "摄像头" if is_cam else "屏幕"
        self.perform(state="thinking", action="look")
        perc = self.perceive(camera=is_cam, screen=not is_cam)
        if not perc.get("ok"):
            err = str(perc.get("error") or "没有拿到画面")
            msg = f"我暂时没看到{label}画面：{err}"
            self.perform(state="idle", expression="sad")
            return {"ok": False, "kind": "look", "text": msg, "error": err, "perception": perc,
                    "frame": {"width": perc.get("width", 0), "height": perc.get("height", 0)}}
        q = str(question or "").strip()
        prompt = q or f"你刚刚通过{label}看到了外面的画面，请用简短口语中文说说你看到了什么。"
        out = self.chat(prompt, perception=perc, max_tokens=max_tokens, temperature=temperature,
                        history=history, use_memory=True, persist=True, speak=False, react=True)
        self.perform(state="idle")
        reply = str(out.get("text") or "").strip()
        if out.get("ok") and reply:
            out["kind"] = "look"
            out["text"] = f"{label}内容：{reply}"
            out["source_kind"] = "camera" if is_cam else "screen"
            out["frame"] = {"width": perc.get("width", 0), "height": perc.get("height", 0),
                            "path": perc.get("path")}
            if speak:
                out["speech"] = self.say(out["text"], lang=lang)
            return out
        return {"ok": False, "kind": "look", "text": f"{label}画面看到了，但回答失败：{out.get('error') or '未知错误'}",
                "perception": perc, "frame": {"width": perc.get("width", 0), "height": perc.get("height", 0)}}

    # ------------------------------------------------------------------ 身体：Live2D/3D 龙女
    def _body_call(self, method: str, *args, **kwargs):
        body = self.companion
        if body is None or not self.cfg.get("body_enabled", True):
            return False
        fn = getattr(body, method, None)
        if not callable(fn):
            return False
        try:
            fn(*args, **kwargs)
            return True
        except Exception:
            return False

    def perform(self, *, state: Optional[str] = None, expression: Optional[str] = None,
                action: Optional[str] = None, say: Optional[str] = None,
                level: Optional[float] = None, gaze: Optional[str] = None,
                duration: Optional[float] = None) -> dict:
        """由超模型统一驱动身体（状态/表情/动作/视线/台词/口型）。"""
        applied: dict[str, Any] = {}
        if state is not None and self._body_call("set_state", state):
            applied["state"] = state
        if expression is not None and self._body_call("set_expression", expression):
            applied["expression"] = expression
        if action is not None:
            acts = action if isinstance(action, (list, tuple)) else [action]
            done = []
            for a in acts:
                if self._body_call("do_action", a, duration):
                    done.append(a)
            if done:
                applied["action"] = done[0] if len(done) == 1 else done
        if gaze is not None and self._body_call("set_gaze", gaze):
            applied["gaze"] = gaze
        if say is not None:
            kw = {"duration": float(duration if duration is not None else max(4.0, min(14.0, len(say) * 0.14)))}
            if self._body_call("say", say, **kw):
                applied["say"] = say[:120]
        if level is not None and self._body_call("set_level", float(level)):
            applied["level"] = float(level)
        applied["body_present"] = self.companion is not None
        return applied

    def detect_emotion(self, text: str) -> str:
        t = str(text or "")
        for rx, expr in _EMOTION_RULES:
            if rx.search(t):
                return expr
        return "neutral"

    def react(self, text: str) -> dict:
        expr = self.detect_emotion(text)
        applied: dict[str, Any] = {"emotion": expr, "body_present": self.companion is not None}
        if self._body_call("set_expression", expr):
            applied["expression"] = expr
        if expr == "happy" and self._body_call("do_action", "nod", 1.2):
            applied["action"] = "nod"
        elif expr in ("sad", "angry") and self._body_call("do_action", "shake", 1.2):
            applied["action"] = "shake"
        return applied

    # ------------------------------------------------------------------ 语音：自研 ASR
    def _asr_dir(self) -> Path:
        return _resolve(self.config, self.cfg.get("asr_model_dir") or "data/speech_multi/pro_asr")

    def _try_self_asr(self, wav_path: str | os.PathLike) -> dict:
        if self._asr is not None:
            text = self._asr.transcribe_wav(wav_path)
            return {"text": str(text or ""), "engine": getattr(self._asr, "name", "amika-self-asr")}
        if self._loaded_asr is None:
            from .selfmodel.speech_asr import AmikaSpeechAsr
            d = self._asr_dir()
            for need in ("speech_asr.npz", "speech_asr_vocab.json", "speech_asr_meta.json"):
                if not (d / need).is_file():
                    raise SuperBodyError(f"自研 ASR 权重缺失：{d / need}")
            self._loaded_asr = AmikaSpeechAsr(d)
        text = self._loaded_asr.transcribe_wav(wav_path)
        return {"text": str(text or ""), "engine": self._loaded_asr.meta.get("engine") or "amika-self-asr-ctc-proto"}

    def transcribe(self, wav_path: str | os.PathLike, *, language: Optional[str] = None) -> dict:
        """自研 ASR 优先；结果空/退化时回退随包 Whisper 运行时（asr_fallback，如实标注）。"""
        p = Path(str(wav_path))
        if not p.is_file():
            return {"ok": False, "error": f"音频不存在：{p}", "text": "", "backend": "none", "fallback": False}
        self_text, self_err = "", ""
        try:
            got = self._try_self_asr(p)
            self_text = str(got.get("text") or "").strip()
            if _asr_text_usable(self_text, language):
                return {"ok": True, "text": self_text, "backend": "self", "engine": got.get("engine"),
                        "fallback": False, "audio": str(p.resolve())}
            self_err = "自研 ASR 结果退化或为空" if self_text else "自研 ASR 返回空结果"
        except Exception as exc:
            self_err = f"自研 ASR: {type(exc).__name__}: {exc}"
        if not self.cfg.get("asr_fallback", True):
            return {"ok": False, "text": self_text, "backend": "self", "fallback": False,
                    "error": self_err, "audio": str(p.resolve())}
        try:
            text, engine = self._whisper_fallback(p, language)
            if _asr_text_usable(text, language):
                return {"ok": True, "text": text, "backend": "whisper_cpp", "engine": engine,
                        "fallback": True, "self_text": self_text, "self_error": self_err,
                        "audio": str(p.resolve())}
            return {"ok": False, "text": text, "backend": "whisper_cpp", "fallback": True,
                    "self_text": self_text, "error": self_err + "；回退结果亦不可用",
                    "audio": str(p.resolve())}
        except Exception as exc:
            return {"ok": False, "text": self_text, "backend": "self", "fallback": False,
                    "error": f"{self_err}；Whisper 回退失败: {type(exc).__name__}: {exc}",
                    "audio": str(p.resolve())}

    def _whisper_fallback(self, p: Path, language: Optional[str]) -> tuple[str, str]:
        """用随包 whisper.cpp 运行时回退识别；优先高精度模型（存在时）。"""
        from .interpret.asr import WhisperCppAsr
        acfg = (self.config.get("interpret") or {}).get("asr") or {}
        binary = _resolve(self.config, acfg.get("binary") or "runtime/asr/whisper-cli.exe")
        high = _resolve(self.config, acfg.get("model_high") or "")
        base = _resolve(self.config, acfg.get("model") or "runtime/asr/models/ggml-base-q5_1.bin")
        model = high if (acfg.get("model_high") and high.is_file()) else base
        asr = WhisperCppAsr(binary, model, threads=int(acfg.get("threads") or 4),
                            language=str(language or acfg.get("language") or "auto"),
                            timeout_s=float(acfg.get("timeout_s") or 120))
        detected, segs = asr.transcribe(p, language=language)
        text = "".join(s.text for s in segs).strip()
        return text, f"whisper.cpp/{model.name}"

    # ------------------------------------------------------------------ 语音：自研 TTS
    def _audio_path(self, out_wav: Optional[str | os.PathLike] = None) -> Path:
        if out_wav is not None:
            p = Path(str(out_wav)).expanduser()
            p.parent.mkdir(parents=True, exist_ok=True)
            return p
        d = _resolve(self.config, self.cfg.get("audio_dir") or "data/superbody/audio")
        d.mkdir(parents=True, exist_ok=True)
        return d / f"amika_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 100000}.wav"

    def _try_self_tts(self, text: str, lang: str, voice: str, out_path: Path) -> dict:
        if self._tts is not None:
            p = self._tts.synthesize(text, lang, out_wav=out_path)
            return {"audio": str(p), "engine": getattr(self._tts, "name", "amika-self-tts")}
        errors: list[str] = []
        experimental = bool(self.cfg.get("experimental_self_tts", False))
        # 1) 阶段 6 上下文感知 TTS（若已训练权重）
        try:
            from .selfmodel.speech_pro import AmikaSpeechPro
            pro = AmikaSpeechPro(voice=voice, config=self.config)
            if pro.available(lang):
                p = pro.synthesize(text, lang, out_wav=out_path, voice=voice)
                return {"audio": str(p), "engine": pro.name}
        except Exception as exc:
            errors.append(f"speech_pro: {type(exc).__name__}: {exc}")
        # 2) 阶段 4/1 自研原型经 ASR 回测仍不可懂；默认不接入自动播报，除非显式开启实验开关
        if experimental:
            try:
                from .selfmodel.speech_corpus import SelfSpeechTtsV3
                tts_mel = SelfSpeechTtsV3(voice=voice, config=self.config, cache_dir=out_path.parent)
                if tts_mel.available(lang):
                    p = tts_mel.synthesize(text, lang, out_wav=out_path, voice=voice)
                    return {"audio": str(p), "engine": tts_mel.name}
            except Exception as exc:
                errors.append(f"SelfSpeechTtsV3: {type(exc).__name__}: {exc}")
            try:
                from .selfmodel.speech import SelfSpeechTts
                tts = SelfSpeechTts(voice=voice, config=self.config, cache_dir=out_path.parent)
                if tts.available(lang):
                    p = tts.synthesize(text, lang, out_wav=out_path, voice=voice)
                    return {"audio": str(p), "engine": tts.name}
                errors.append("SelfSpeechTts 权重不可用")
            except Exception as exc:
                errors.append(f"SelfSpeechTts: {type(exc).__name__}: {exc}")
        # 3) 可懂度兜底：优先 Windows 本机语音，避免把不可懂自研原型直接播出去
        if bool(self.cfg.get("tts_native_fallback", True)):
            try:
                from .interpret.tts_native import WindowsNativeTts
                tcfg = ((self.config.get("interpret") or {}).get("tts") or {})
                native = WindowsNativeTts(
                    voices=tcfg.get("native_voices") or None,
                    cache_dir=out_path.parent,
                    rate=int(tcfg.get("rate") or 0),
                    enabled=bool(tcfg.get("native_enabled", True)),
                    voice=None,
                )
                if native.available(lang):
                    p = native.synthesize(text, lang, out_wav=out_path)
                    return {"audio": str(p), "engine": "windows-native", "fallback": True}
                errors.append("Windows 原生语音不可用")
            except Exception as exc:
                errors.append(f"WindowsNativeTts: {type(exc).__name__}: {exc}")
        raise SuperBodyError("；".join(errors) or "自研 TTS 不可用")

    def synthesize(self, text: str, *, lang: Optional[str] = None, out_wav: Optional[str | os.PathLike] = None,
                   voice: Optional[str] = None) -> dict:
        t = str(text or "").strip()
        if not t:
            return {"ok": False, "error": "要合成的文本为空", "audio": "", "backend": "none"}
        cfg = self.cfg
        lg = str(lang or self.config.get("interpret", {}).get("target_lang") or "zh-CN")
        vc = str(voice or cfg.get("tts_voice") or "longnv")
        path = self._audio_path(out_wav)
        try:
            got = self._try_self_tts(t[:400], lg, vc, path)
            is_native = bool(got.get("fallback", False))
            return {"ok": True, "backend": "native" if is_native else "self",
                    "engine": got.get("engine"), "audio": got.get("audio"),
                    "fallback": is_native, "text": t[:400], "lang": lg, "voice": vc}
        except Exception as exc:
            return {"ok": False, "backend": "self", "audio": "", "fallback": False,
                    "error": f"自研 TTS 不可用：{exc}", "text": t[:400], "lang": lg}

    def say(self, text: str, *, lang: Optional[str] = None, voice: Optional[str] = None,
            block: bool = True, out_wav: Optional[str | os.PathLike] = None) -> dict:
        """合成并播放，同时用音频包络驱动身体口型。"""
        info = self.synthesize(text, lang=lang, out_wav=out_wav, voice=voice)
        if not info.get("ok") or not info.get("audio"):
            return info
        audio = str(info["audio"])
        try:
            from .interpret import tts as tts_mod
            levels = None
            try:
                levels = tts_mod.wav_levels(audio, fps=20)
            except Exception:
                levels = None
            self.perform(state="speaking")
            body = self.companion
            cb = getattr(body, "set_level", None) if callable(getattr(body, "set_level", None)) else None
            self._tts_stop.clear()
            tts_mod.play_wav(audio, block=block, levels=levels, on_level=cb,
                             stop_event=self._tts_stop, fps=20)
            if cb is not None:
                try:
                    cb(0.0)
                except Exception:
                    pass
            self.perform(state="idle")
            info["played"] = True
        except Exception as exc:
            self.last_error = f"say: {type(exc).__name__}: {exc}"
            info["played"] = False
            info["play_error"] = f"{type(exc).__name__}: {exc}"
            self.perform(state="idle")
        return info

    def stop_speaking(self) -> None:
        self._tts_stop.set()

    # ------------------------------------------------------------------ 实时语音互动
    def _record_wav(self, seconds: Optional[float] = None) -> str:
        secs = float(seconds or self.cfg.get("realtime_seconds") or 5.0)
        if self._recorder is not None:
            return str(self._recorder(secs))
        if self.assistant is not None and hasattr(self.assistant, "record_wav"):
            return str(self.assistant.record_wav(secs))
        raise SuperBodyError("没有可用的录音器（请通过桌宠助手或注入 recorder 使用实时语音）")

    def _vad_filter(self, wav_path: str | os.PathLike) -> dict:
        """VAD 端点检测：返回是否有人声、语音区间与裁剪后的 WAV（失败时透传原音频）。"""
        out = {"enabled": True, "has_speech": True, "segments": [], "trimmed": str(wav_path)}
        try:
            from .selfmodel.audio_vad import EnergyVad, read_wav_pcm16
            rate, pcm = read_wav_pcm16(wav_path)
            vad = EnergyVad(threshold=float(self.cfg.get("vad_threshold") or 0.012),
                            min_speech_ms=int(self.cfg.get("vad_min_speech_ms") or 250),
                            min_silence_ms=int(self.cfg.get("vad_min_silence_ms") or 350))
            segs = vad.segments(pcm, sample_rate=rate)
            out["segments"] = [[round(a, 2), round(b, 2)] for a, b in segs]
            if not segs:
                out["has_speech"] = False
                return out
            # EnergyVad 的 segment 已包含 pad_ms 前后缓冲，这里不再重复外扩
            start = max(0.0, segs[0][0])
            end = min(len(pcm) / 2.0 / rate, segs[-1][1])
            if end <= start:
                return out
            i0, i1 = int(start * rate) * 2, int(end * rate) * 2
            trimmed = pcm[i0:i1]
            d = _resolve(self.config, self.cfg.get("audio_dir") or "data/superbody/audio")
            d.mkdir(parents=True, exist_ok=True)
            tp = d / f"vad_{time.strftime('%Y%m%d_%H%M%S')}_{time.time_ns() % 100000}.wav"
            with wave.open(str(tp), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(trimmed)
            out["trimmed"] = str(tp)
            out["kept_seconds"] = round(end - start, 2)
            return out
        except Exception as exc:
            out["error"] = f"{type(exc).__name__}: {exc}"
            return out

    def listen_once(self, seconds: Optional[float] = None, *, speak: Optional[bool] = None,
                    camera: bool = False, screen: bool = False,
                    history: Optional[list] = None, lang: Optional[str] = None,
                    **chat_kw) -> dict:
        """实时语音一轮：录音 → VAD 端点检测 → 自研 ASR → 超模型（可带摄像头/屏幕）→ 自研 TTS 播报。"""
        try:
            wav = self._record_wav(seconds)
        except Exception as exc:
            self.last_error = f"record: {type(exc).__name__}: {exc}"
            return {"ok": False, "kind": "voice", "text": f"录音失败：{type(exc).__name__}: {exc}",
                    "error": self.last_error}
        vad_info = {"enabled": False, "has_speech": True, "segments": [], "trimmed": wav}
        asr_wav = wav
        if self.cfg.get("vad_enabled", True):
            vad_info = self._vad_filter(wav)
            if not vad_info.get("has_speech", True):
                return {"ok": False, "kind": "voice", "text": "没有检测到说话声（VAD 静音）",
                        "vad": vad_info, "audio": wav, "error": "vad_silence"}
            asr_wav = str(vad_info.get("trimmed") or wav)
        wake_info: dict = {"enabled": False}
        if self.cfg.get("wakeword_enabled", True):
            try:
                wdir = _resolve(self.config, self.cfg.get("wakeword_dir") or "data/superbody/wakeword")
                if Path(wdir).is_dir() and any(Path(wdir).glob("*.npz")):
                    from .selfnative import WakeWordDetector
                    det = WakeWordDetector(wdir, threshold=float(self.cfg.get("wakeword_threshold") or 0.22))
                    if det.templates:
                        wm = det.match_file(asr_wav)
                        wake_info = {"enabled": True, **wm}
                        if not wm.get("matched"):
                            return {"ok": False, "kind": "voice", "text": "未检测到唤醒词（自研模板匹配）",
                                    "wakeword": wake_info, "vad": vad_info, "audio": wav,
                                    "error": "wakeword_not_matched"}
            except Exception as exc:
                wake_info = {"enabled": False, "error": f"{type(exc).__name__}: {exc}"}
        asr = self.transcribe(asr_wav, language=lang)
        if not asr.get("ok") or not str(asr.get("text") or "").strip():
            return {"ok": False, "kind": "voice", "text": "没有识别出语音内容", "asr": asr,
                    "vad": vad_info, "audio": wav, "error": asr.get("error")}
        text = str(asr.get("text") or "").strip()
        perc = None
        if camera or screen:
            perc = self.perceive(camera=camera, screen=screen)
            if not perc.get("ok"):
                return {"ok": False, "kind": "voice", "text": f"语音已识别为「{text}」，但画面获取失败：{perc.get('error')}",
                        "asr": asr, "perception": perc, "transcript": text}
        out = self.chat(text, perception=perc, history=history, lang=lang, **chat_kw)
        out["kind"] = "voice"
        out["asr"] = asr
        out["vad"] = vad_info
        out["wakeword"] = wake_info
        out["transcript"] = text
        out["audio"] = wav
        out["asr_audio"] = asr_wav
        if out.get("ok") and (speak if speak is not None else True):
            out["speech"] = self.say(str(out.get("text") or ""), lang=lang)
        return out

    def start_realtime(self, *, seconds: Optional[float] = None, max_turns: int = 0,
                       speak: bool = True, camera: bool = False, screen: bool = False,
                       on_result: Optional[Callable[[dict], None]] = None,
                       lang: Optional[str] = None, **chat_kw) -> bool:
        """启动连续语音对话线程；max_turns=0 表示直到 stop_realtime()。"""
        if self._realtime_thread is not None and self._realtime_thread.is_alive():
            return False
        self._realtime_stop.clear()
        self._realtime_stats.update({"turns": 0, "errors": 0, "started_at": time.time()})
        self._realtime_stop.clear()

        def _loop():
            turns = 0
            while not self._realtime_stop.is_set() and (max_turns <= 0 or turns < max_turns):
                res = self.listen_once(seconds, speak=speak, camera=camera, screen=screen,
                                       lang=lang, **chat_kw)
                turns += 1
                if res.get("ok"):
                    self._realtime_stats["turns"] += 1
                    self._realtime_stats["last_text"] = res.get("transcript") or ""
                    self._realtime_stats["last_reply"] = res.get("text") or ""
                else:
                    self._realtime_stats["errors"] += 1
                    self._realtime_stats["last_text"] = res.get("text") or ""
                if on_result is not None:
                    try:
                        on_result(res)
                    except Exception:
                        pass
                if not self._realtime_stop.is_set() and (max_turns <= 0 or turns < max_turns):
                    time.sleep(0.15)

        self._realtime_thread = threading.Thread(target=_loop, name="amika-superbody-realtime", daemon=True)
        self._realtime_thread.start()
        return True

    def stop_realtime(self, timeout: float = 2.0) -> None:
        self._realtime_stop.set()
        self.stop_speaking()
        t = self._realtime_thread
        if t is not None and t.is_alive():
            t.join(timeout=timeout)

    def realtime_status(self) -> dict:
        t = self._realtime_thread
        st = dict(self._realtime_stats)
        st.update({"running": bool(t is not None and t.is_alive()),
                   "seconds": float(self.cfg.get("realtime_seconds") or 5.0)})
        return st

    # ------------------------------------------------------------------ 状态 / 清理
    def _component_status(self) -> dict:
        out: dict[str, Any] = {"brain": {}, "vision": {}, "memory": {}, "asr": {}, "tts": {}, "body": {}}
        try:
            b = self.resolve_brain()
            if b is not None:
                st = b.status() if hasattr(b, "status") else {"type": getattr(b, "provider_type", type(b).__name__)}
                out["brain"] = {"present": True, "type": getattr(b, "provider_type", type(b).__name__),
                                "model_id": getattr(b, "model_id", st.get("model_id") if isinstance(st, dict) else ""),
                                "engine": st.get("engine") if isinstance(st, dict) else None,
                                "status": st}
            else:
                out["brain"] = {"present": False}
        except Exception as exc:
            out["brain"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            self.vision  # 懒加载实例化，不在状态查询时真正打开摄像头
            vcfg = self.config.get("vision") if isinstance(self.config.get("vision"), dict) else {}
            out["vision"] = {"present": True, "camera_enabled": bool(self.cfg.get("camera_enabled", True)),
                             "camera_index": vcfg.get("camera", 0), "screen": True,
                             "vision_enabled": bool(vcfg.get("enabled", False))}
        except Exception as exc:
            out["vision"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            mem = self.memory
            if mem is None:
                out["memory"] = {"present": False, "enabled": False}
            else:
                n = None
                if hasattr(mem, "list_memories"):
                    try:
                        n = len(mem.list_memories(limit=500) or [])
                    except Exception:
                        n = None
                out["memory"] = {"present": True, "count": n, "db": str(getattr(mem, "db_path", ""))}
        except Exception as exc:
            out["memory"] = {"present": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            d = self._asr_dir()
            present = all((d / f).is_file() for f in ("speech_asr.npz", "speech_asr_vocab.json", "speech_asr_meta.json"))
            meta = {}
            if present:
                import json
                meta = json.loads((d / "speech_asr_meta.json").read_text(encoding="utf-8"))
            out["asr"] = {"backend": "self", "dir": str(d), "self_available": present,
                          "fallback": False, "external_fallback": False,
                          "params": meta.get("params"), "vocab_size": meta.get("vocab_size"),
                          "eval_cer": meta.get("eval_cer"), "boundary": meta.get("boundary") or "自研 ASR 小语料原型"}
        except Exception as exc:
            out["asr"] = {"self_available": False, "error": f"{type(exc).__name__}: {exc}"}
        try:
            engines = []
            self_avail = False
            for cls_name, mod_name in (("AmikaSpeechPro", "speech_pro"), ("SelfSpeechTts", "speech")):
                try:
                    mod = __import__(f"amika_ng.selfmodel.{mod_name}", fromlist=[cls_name])
                    obj = getattr(mod, cls_name)()
                    ok = bool(obj.available("zh-CN")) if hasattr(obj, "available") else False
                    engines.append({"name": getattr(obj, "name", cls_name), "available": ok})
                    self_avail = self_avail or ok
                except Exception as exc:
                    engines.append({"name": cls_name, "available": False, "error": str(exc)[:120]})
            out["tts"] = {"backend": "self", "self_available": self_avail,
                          "fallback": False, "external_fallback": False, "engines": engines}
        except Exception as exc:
            out["tts"] = {"self_available": False, "error": f"{type(exc).__name__}: {exc}"}
        comp = self.companion
        if comp is None:
            out["body"] = {"present": False}
        else:
            st = {}
            try:
                st = comp.status() if hasattr(comp, "status") else {}
            except Exception:
                st = {}
            out["body"] = {"present": True, "type": type(comp).__name__,
                           "state": st.get("state") if isinstance(st, dict) else None,
                           "renderer": (st.get("renderer") or {}).get("engine") if isinstance(st, dict) and isinstance(st.get("renderer"), dict) else None}
        return out

    # ------------------------------------------------------------------ 0.30.0 拟人聊天 / 自研会议 / 视频字幕
    def small_talk(self, text: str, *, history: Optional[list] = None, lang: Optional[str] = None,
                   local_only: bool = False, speak: bool = False) -> dict:
        """日常闲聊：默认走超模型 + 拟人口吻提示；local_only=True 时用本地自研人格引擎即时回复。"""
        if local_only:
            from .selfchat import HumanLikeChat
            chat = HumanLikeChat()
            if history:
                chat.history = [dict(h) for h in history[-10:] if isinstance(h, dict)][-10:]
            out = chat.reply(text, lang=lang, use_brain=False)
            out["kind"] = "chat"
            out["speaker"] = "Amika"
            return out
        out = self.chat(text, history=history, lang=lang, human=True, use_memory=True)
        if not out.get("ok"):
            from .selfchat import HumanLikeChat
            fallback = HumanLikeChat().reply(text, lang=lang, use_brain=False)
            fallback["kind"] = "chat"
            fallback["fallback_reason"] = out.get("error")
            return fallback
        out["kind"] = "chat"
        if speak and out.get("ok"):
            out["speech"] = self.say(str(out.get("text") or ""), lang=lang)
        return out

    def meeting_minutes(self, text: str = "", *, title: str = "会议纪要",
                        segments: Optional[list[dict]] = None, wav: Optional[str | os.PathLike] = None) -> dict:
        """自研会议纪要：支持直接文本、结构化 segments 或 WAV（自研 VAD+ASR）输入。"""
        from .selfmedia import SelfMeeting
        mt = SelfMeeting(title)
        for s in segments or []:
            if isinstance(s, dict) and str(s.get("text") or "").strip():
                mt.add_segment(str(s["text"]), start=s.get("start"), end=s.get("end"),
                               speaker=str(s.get("speaker") or "说话人"))
        if text:
            mt.add_transcript(text)
        ingest = None
        if wav:
            ingest = mt.ingest_wav(wav, superbody=self)
        out = mt.summarize()
        out.update({"segments": list(mt.segments), "notes": list(mt.notes),
                    "ingest": ingest, "markdown": mt.to_markdown()})
        return out

    def video_subtitles(self, wav_path: Optional[str | os.PathLike] = None, *,
                        srt_path: Optional[str | os.PathLike] = None,
                        out_path: Optional[str | os.PathLike] = None,
                        target_lang: Optional[str] = None, source_lang: Optional[str] = None) -> dict:
        """自研视频字幕同传：已有 SRT → 翻译导出；WAV → 自研 VAD+ASR+短语翻译生成带时间轴字幕。"""
        from . import selfmedia as sm
        tgt = target_lang or self.cfg.get("subtitle_lang") or "zh-CN"
        if srt_path:
            return sm.translate_srt_file(srt_path, out_path, tgt, source_lang)
        if wav_path:
            return sm.subtitles_from_wav(wav_path, out_path, tgt, source_lang, superbody=self)
        raise ValueError("video_subtitles 需要 wav_path 或 srt_path")

    def input_text(self, text: str, *, method: str = "auto", interval_ms: int = 0) -> dict:
        """0.30.0 自研电脑输入：向当前前台窗口输入文字（中文默认剪贴板粘贴）。"""
        from .selfinput import type_text
        return type_text(text, method=method, interval_ms=interval_ms)

    def press_key(self, key: str, *, repeat: int = 1) -> dict:
        from .selfinput import press_key
        return press_key(key, repeat=repeat)

    def click(self, x: Optional[int] = None, y: Optional[int] = None, *, button: str = "left",
              clicks: int = 1) -> dict:
        from .selfinput import click
        return click(x, y, button=button, clicks=clicks)

    def rescue_kernel_status(self) -> dict:
        """超模型内置救援内核状态（0.33.0：救援内核并入超模统一调度）。"""
        from . import superrescue
        return superrescue.rescue_kernel_status(self.cfg)

    def rescue_kernel_action(self, action: str = "status", args: Optional[dict] = None, *,
                             confirm: bool = False, allow_dangerous: bool = False) -> dict:
        from . import superrescue
        return superrescue.rescue_kernel_action(action, args, confirm=confirm,
                                                allow_dangerous=allow_dangerous, config=self.cfg)

    def status(self) -> dict:
        comps = self._component_status()
        return {
            "ok": True, "name": self.name, "version": self.VERSION, "enabled": self.enabled(),
            "unified": True,
            "capabilities": ["text", "vision_camera", "vision_screen", "image_condition", "long_term_memory",
                             "self_asr", "self_tts", "live2d_body", "realtime_voice", "persona", "emotion"],
            "persona": self.persona_status(),
            "components": comps,
            "capability_hub": self.hub.status(),
            "rescue_kernel": self.rescue_kernel_status(),
            "storage": self.storage_status(),
            "realtime": self.realtime_status(),
            "boundaries": [
                "自研 ASR/TTS 仍为小语料原型，不等同于听懂所有语言或真人级语音",
                "摄像头视觉依赖本机摄像头与自研视觉引擎；无摄像头时会如实返回失败",
                "全链路自研托底：大脑只走 Amika-Super（含内置 Lite 后备），ASR/TTS 只走自研，不再回退本地大模型/Whisper/本地 TTS",
            ],
            "last_error": self.last_error or None,
        }

    def close(self) -> None:
        if self.cfg.get("compact_on_close"):
            try:
                self.compact_storage()
            except Exception:
                pass
        try:
            self.stop_realtime(timeout=0.5)
        except Exception:
            pass
        if self._owns_brain and self._brain is not None:
            try:
                if hasattr(self._brain, "close"):
                    self._brain.close()
            except Exception:
                pass
            self._brain = None
            self._owns_brain = False
        if self._owns_memory and self._memory is not None:
            try:
                self._memory.close()
            except Exception:
                pass
            self._memory = None
            self._owns_memory = False


# 兼容别名
SuperBody = SuperMultimodal
SuperModelBody = SuperMultimodal
