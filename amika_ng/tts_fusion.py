"""自研融合 TTS（0.25.0）：自研多模态超模型前端规划 + 自研音色库 + 本地 TTS 后端。

为什么不是“让自研超模型直接出声”：
    当前 Amika 自研超模型是文本/视觉条件 token → 文本的轻量 Transformer（约 25 万参数），
    没有声学解码器、声码器（vocoder）与音频 token 词表，不能直接生成可听语音。
可以做到且已经落地的“自研融合”：
    1) 自研超模型（可选）做语义/情绪/场景规划，输出播报风格（温柔/活力/庄重/悲伤…）；
       模型不可用或输出不靠谱时自动回退确定性规则规划；
    2) 多语言/方言模块把文本规范化（粤语、四川话等 → 普通话表达）；
    3) VoiceBank 选音色（内置/参考编译/语音包映射）；
    4) 本地 TTS（Windows 原生 SAPI / Piper / VoiceStudio 本地）合成波形，VoiceBank DSP 变声。
"""
from __future__ import annotations

import re
import time
from pathlib import Path
from typing import Any, Optional

from . import lingua_boost as lb
from . import voicebank as vb

_STYLE_KEYWORDS: dict[str, tuple[str, ...]] = {
    "gentle": ("温柔", "安抚", "晚安", "抱抱", "别难过", "慢慢来", "放松"),
    "cheerful": ("开心", "哈哈", "太好了", "加油", "恭喜", "棒", "快乐", "冲"),
    "serious": ("警告", "注意", "安全", "合同", "法律", "风险", "紧急", "故障", "警报"),
    "sad": ("难过", "遗憾", "抱歉", "对不起", "离开", "失去", "伤心"),
    "story": ("从前", "故事", "传说", "很久以前", "话说", "古时候"),
    "news": ("播报", "新闻", "通知", "公告", "报告", "会议纪要"),
}

_STYLE_VOICE: dict[str, str] = {
    "gentle": "moli_rouhe",
    "cheerful": "moli_huoli",
    "serious": "bogao",
    "sad": "moli_rouhe",
    "story": "storyteller",
    "news": "moli_zhixing",
    "default": "",
}


def _chunk_text(text: str, max_chars: int = 80) -> list[str]:
    s = str(text or "").strip()
    if not s:
        return []
    parts = re.split(r"(?<=[。！？!?；;\n])", s)
    chunks: list[str] = []
    buf = ""
    for p in parts:
        p = p.strip()
        if not p:
            continue
        if len(buf) + len(p) <= max_chars:
            buf += p
        else:
            if buf:
                chunks.append(buf)
            while len(p) > max_chars:
                chunks.append(p[:max_chars])
                p = p[max_chars:]
            buf = p
    if buf:
        chunks.append(buf)
    return chunks or [s[:max_chars]]


def _rule_style(text: str, voice: Optional[str]) -> str:
    t = str(text or "")
    scores: dict[str, int] = {}
    for style, kws in _STYLE_KEYWORDS.items():
        n = sum(1 for k in kws if k in t)
        if n:
            scores[style] = n
    if not scores:
        return "default"
    return max(scores, key=scores.get)


def _supermodel_style(text: str, config: Optional[dict] = None) -> tuple[str, dict]:
    """尝试让自研超模型给出情绪/播报风格；失败静默回退规则。"""
    info: dict[str, Any] = {"used": False, "model": "", "raw": "", "error": ""}
    try:
        from .selfmodel.backend import SelfModelBackend
        backend = SelfModelBackend(config={}, full_config=config or {})
        prompt = ("请判断下面这句话适合的语音风格，只回答一个词：温柔、活力、庄重、悲伤、说书、播报。\n" + str(text)[:200])
        res = backend.answer(prompt, max_new_tokens=12, temperature=0.0)
        raw = str((res or {}).get("text") or "").strip()
        info.update({"used": True, "model": str((res or {}).get("model") or "amika"), "raw": raw})
        mapping = {"温柔": "gentle", "活力": "cheerful", "庄重": "serious", "悲伤": "sad",
                   "说书": "story", "播报": "news", "开心": "cheerful", "严肃": "serious"}
        for k, v in mapping.items():
            if k in raw:
                info["style"] = v
                return v, info
        # 模型输出不含可识别风格词时，不用它做决定，交给规则
        info["style"] = ""
        return "", info
    except Exception as exc:
        info["error"] = f"{type(exc).__name__}: {exc}"
        return "", info


def plan_speech(text: str, *, lang: str = "zh-CN", voice: Optional[str] = None,
                style: Optional[str] = None, config: Optional[dict] = None,
                use_supermodel: bool = True) -> dict:
    """融合前端：方言规范化 + 多语言检测 + 风格/音色选择 + 分句。"""
    raw = str(text or "").strip()
    if not raw:
        raise ValueError("要合成的文本为空")
    enh = lb.enhance_transcript(raw, detected_lang=lang or "auto", config=config)
    planned = str(enh.get("text") or raw).strip()
    chosen_style = str(style or "").strip().lower()
    sm = {"used": False, "model": "", "raw": "", "error": ""}
    if not chosen_style and use_supermodel:
        sm_style, sm_info = _supermodel_style(planned, config)
        sm = sm_info
        chosen_style = sm_style
    rule = _rule_style(planned, voice)
    if not chosen_style:
        chosen_style = rule
    # 音色：显式 voice > 风格映射 > 默认音色 > longnv
    resolved = vb.resolve_voice(voice, config) if voice else None
    if not resolved and chosen_style != "default":
        resolved = vb.resolve_voice(_STYLE_VOICE.get(chosen_style, ""), config) if _STYLE_VOICE.get(chosen_style) else None
    if not resolved:
        resolved = vb.default_voice(config) or vb.resolve_voice("longnv", config)
    chunks = _chunk_text(planned)
    pauses = [0.12] * max(0, len(chunks) - 1)
    return {
        "ok": True, "raw_text": raw, "planned_text": planned, "lang": enh.get("lang", lang),
        "dialect": enh.get("dialect", ""), "style": chosen_style, "voice": resolved["id"] if resolved else "longnv",
        "voice_name": resolved.get("name", resolved["id"]) if resolved else "longnv",
        "chunks": chunks, "pauses": pauses, "chunk_count": len(chunks),
        "normalized": bool(enh.get("changed")), "dialect_rules": enh.get("applied") or [],
        "supermodel": sm,
        # 只有自研超模型真正给出可识别风格时才标 super-fusion；仅被调用但输出跑偏则如实标规则融合
        "planner": "amika-super-fusion" if (sm.get("used") and sm.get("style")) else "amika-fusion-rules",
    }


def synthesize_fusion(text: str, *, voice: Optional[str] = None, lang: str = "zh-CN",
                       style: Optional[str] = None, out_path: Optional[str | Path] = None,
                       config: Optional[dict] = None, backend: str = "auto",
                       use_supermodel: bool = True) -> dict:
    """自研融合 TTS：规划 → 本地 TTS → VoiceBank 音色后处理（逐句合成后拼接）。"""
    plan = plan_speech(text, lang=lang, voice=voice, style=style, config=config, use_supermodel=use_supermodel)
    from . import voice_studio as vs
    vcfg = config or {}
    chunks = plan["chunks"] or [plan["planned_text"]]
    out_final = Path(out_path).expanduser().resolve() if out_path else None
    if len(chunks) == 1 and out_final is not None:
        info = vs.synthesize(chunks[0], voice=plan["voice"], lang=plan["lang"] or lang,
                             backend=backend, out_path=out_final, config=vcfg)
        if out_final is not None and Path(str(info.get("audio") or "")) != out_final:
            import shutil as _sh
            src = Path(str(info.get("audio") or ""))
            if src.is_file():
                out_final.parent.mkdir(parents=True, exist_ok=True)
                _sh.copy2(src, out_final)
                info["audio"] = str(out_final)
                info["bytes"] = out_final.stat().st_size
        info.update({"ok": True, "fusion": True, "planner": plan["planner"],
                     "planned_text": plan["planned_text"], "style": plan["style"],
                     "voice": plan["voice"], "voice_name": plan["voice_name"],
                     "chunks": chunks, "chunk_count": len(chunks), "normalized": plan["normalized"],
                     "dialect": plan["dialect"], "dialect_rules": plan["dialect_rules"],
                     "supermodel": plan["supermodel"]})
        return info
    tmp_dir = vs.output_dir(vcfg) / "fusion_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    paths: list[Path] = []
    infos: list[dict] = []
    for i, chunk in enumerate(chunks):
        p = tmp_dir / f"{stamp}_{i}.wav"
        inf = vs.synthesize(chunk, voice=plan["voice"], lang=plan["lang"] or lang,
                            backend=backend, out_path=p, config=vcfg)
        paths.append(Path(inf["audio"]))
        infos.append(inf)
    merged = out_final or (vs.output_dir(vcfg) / f"fusion_{stamp}.wav")
    merge_info = merge_wavs(paths, merged, pause_s=0.12)
    result = dict(infos[-1] if infos else {})
    result.update({"ok": True, "fusion": True, "audio": str(merged), "bytes": Path(merged).stat().st_size,
                   "duration_s": merge_info.get("duration_s"), "backend": result.get("backend", "local"),
                   "engine": result.get("engine", ""), "voice": plan["voice"], "voice_name": plan["voice_name"],
                   "lang": plan["lang"] or lang, "planner": plan["planner"],
                   "planned_text": plan["planned_text"], "style": plan["style"], "chunks": chunks,
                   "chunk_count": len(chunks), "normalized": plan["normalized"], "dialect": plan["dialect"],
                   "dialect_rules": plan["dialect_rules"], "supermodel": plan["supermodel"]})
    return result


def merge_wavs(paths: list[str | Path], out_path: str | Path, *, pause_s: float = 0.12) -> dict:
    """把多段 WAV 用纯标准库拼接（要求同采样率/声道/位深；不同则重采样转单声道）。"""
    import wave
    chunks: list[tuple[list[float], int]] = []
    for p in paths:
        samples, sr = vb._read_wav(p)
        chunks.append((samples, sr))
    if not chunks:
        raise ValueError("没有可合并的音频")
    target_sr = chunks[0][1]
    out: list[float] = []
    for idx, (samples, sr) in enumerate(chunks):
        if sr != target_sr:
            samples = vb._resample_linear(samples, sr / float(target_sr))
        out.extend(samples)
        if idx < len(chunks) - 1 and pause_s > 0:
            out.extend([0.0] * int(target_sr * pause_s))
    out_p = Path(out_path)
    vb._write_wav(out_p, out, target_sr)
    return {"ok": True, "audio": str(out_p), "duration_s": round(len(out) / target_sr, 3),
            "chunks": len(chunks), "sample_rate": target_sr}


def fusion_status(config: Optional[dict] = None) -> dict:
    try:
        from .selfmodel import backend as _smb
        sm_available = True
        sm_note = "自研超模型作为前端风格/语义规划器（不直接生成声波）"
    except Exception as exc:
        sm_available = False
        sm_note = f"自研超模型不可用：{exc}"
    return {
        "ok": True, "mode": "amika-super-fusion",
        "frontend": "Amika 自研超模型（可选）+ 规则规划器",
        "normalizer": "lingua_boost（多语言/方言规范化）",
        "timbre": "voicebank（内置/编译/语音包映射音色 + 自研 DSP）",
        "backend": "Windows 原生 SAPI / Piper / VoiceStudio 本地回退（系统本地 TTS，不是其它本地大模型）",
        "supermodel_available": sm_available, "note": sm_note,
        "voicebank": {"count": len(vb.list_voices(config))},
        "boundary": "融合 TTS 的声波仍由轻量本地 TTS + 自研 DSP 生成；自研超模型只做前端规划，不冒充声学大模型。",
    }


__all__ = ["plan_speech", "synthesize_fusion", "merge_wavs", "fusion_status"]