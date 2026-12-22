"""提示词契约与失败分诊（clean-room：只借鉴 topic:jimeng 生态公开文档里的经验思想，不复制任何源码/原文）。

来源思想（详见 docs/cleanroom_oss_landscape_2026.md §8）：
1. 即梦类模型有“提示词字符预算”经验上限（超长会 InvalidNode）；过长是失败首因之一；
2. 失败要分诊：先按返回信号分类（超长/审核/限流/超时/鉴权），再针对性修，不要盲目重抽；
3. 视频提示词用“结构化契约”：素材说明 + 一句话概述 + 时间轴（分段连续）+ 全局补充/限制；
4. 少量高风险措辞（极端特写+面部细节、强负向人格词等）容易触发内容审核，应在提交前给出替换建议（仅提示，不拦截）。

本模块只做：字符预算与结构 lint、视频契约拼装/解析、失败分类 → 修复建议（playbook）。
"""
from __future__ import annotations

import re
from typing import Optional

# kind -> (warn_at, error_at) 字符数；依据：生态经验“理想 1200–1400、硬上限约 1500–1600”，留出余量
PROMPT_BUDGET = {
    "image": (1400, 1600),
    "image_edit": (1400, 1600),
    "video": (1400, 1800),
}

# 仅作 warn（不拦截）：高风险措辞 → 建议替换（自研整理）
RISKY_PHRASES = [
    (re.compile(r"\b(sinister|menacing(ly)?|dark intent|possessive gaze)\b", re.I), "强负向人格/情绪词", "改用氛围词（moody / focused / dramatic）"),
    (re.compile(r"extreme close-?up", re.I), "极端特写易叠加面部审核", "改用 medium close-up / medium shot"),
    (re.compile(r"(blush on cheeks|pink blush|脸颊泛红|脸红)", re.I), "面部特写 + 泛红描述易触发审核", "弱化为 rose tint / pink glow 或删除"),
    (re.compile(r"\bdark (cyan|teal|shadows?|particles?|wood)\b", re.I), "“dark + 颜色/阴影”组合易误触发", "改用 deep / soft 等中性词"),
    (re.compile(r"(反派|磕CP|不死心)", re.I), "中文敏感/亚文化词", "换中性表述"),
]

_CHAPTER = ("素材", "一句话", "概述", "时间轴", "镜头", "全局", "限制", "角色", "风格", "风格基调", "画面")


def finding(fid: str, message: str, severity: str = "warn", suggestion: str = "") -> dict:
    d = {"id": fid, "severity": severity, "message": message}
    if suggestion:
        d["suggestion"] = suggestion
    return d


def prompt_budget(kind: str = "image") -> tuple[int, int]:
    return PROMPT_BUDGET.get(str(kind or "image").lower(), PROMPT_BUDGET["image"])


def lint_prompt(prompt: str, kind: str = "image") -> list[dict]:
    """提交前 lint：字符预算（warn/error）、高风险措辞（warn）、视频缺时间轴（warn）。"""
    out: list[dict] = []
    text = str(prompt or "")
    warn_at, err_at = prompt_budget(kind)
    n = len(text)
    if n > err_at:
        out.append(finding("prompt.budget_exceeded", f"提示词 {n} 字符，超过经验硬上限 {err_at}（易触发 InvalidNode/超长失败）", "error",
                           f"压到 {warn_at} 字符以内，删掉重复修饰与次要细节"))
    elif n > warn_at:
        out.append(finding("prompt.budget_warn", f"提示词 {n} 字符，高于理想区间上限 {warn_at}", "warn",
                           "精简到 1200–1400 字符更稳"))
    for rx, why, sug in RISKY_PHRASES:
        m = rx.search(text)
        if m:
            out.append(finding("prompt.risky_phrase", f"高风险措辞「{m.group(0)}」：{why}", "warn", sug))
    if str(kind).lower() == "video" and n > 0:
        has_time = bool(re.search(r"(\d+\s*[-–~—]\s*\d+\s*秒|\d{1,2}:\d{2}\s*[-–]\s*\d{1,2}:\d{2}|0-\d+\s*秒|时间轴)", text))
        if not has_time:
            out.append(finding("prompt.video.no_timeline", "视频提示词没有时间轴分段（模型容易糊动/跳戏）", "warn",
                               "用 build_video_prompt 生成【时间轴】结构，或补 0-3秒 / 3-6秒 分段"))
    return out


# --------------------------------------------------------------------------- 视频结构化契约（自研模板）
def _fmt_t(sec: float) -> str:
    sec = max(0, int(round(sec)))
    return f"{sec // 60:d}:{sec % 60:02d}" if sec >= 60 else f"{sec}秒"


def build_video_prompt(concept: str, *, duration: float, shots: list[dict], style: str = "",
                       assets: Optional[list[dict]] = None, constraints: str = "",
                       dialogue: str = "", audio: str = "", negative: str = "") -> str:
    """拼结构化视频提示词：素材说明 + 一句话概述 + 全局设定 + 时间轴 + 全局补充。

    shots: [{"t0": 0, "t1": 3, "desc": "...", "camera": "...", "dialogue": "...", "sfx": "..."}]（秒）
    assets: [{"ref": "@图片1", "role": "角色A 面孔/发型", "scope": "全片", "forbid": "不要迁移其服装"}]
    """
    lines: list[str] = []
    if assets:
        lines.append("【素材说明】")
        for a in assets:
            ref = str(a.get("ref") or "").strip()
            role = str(a.get("role") or "").strip()
            scope = str(a.get("scope") or "全片").strip()
            forbid = str(a.get("forbid") or "").strip()
            if ref and role:
                lines.append(f"{ref} 用于{role}（范围：{scope}）" + (f"；{forbid}" if forbid else "") + "。")
        lines.append("")
    lines.append("【一句话概述】")
    lines.append(str(concept or "").strip() or "（缺概述）")
    lines.append("")
    glob = []
    if style:
        glob.append(f"视觉风格：{style}")
    if audio:
        glob.append(f"声音：{audio}")
    if dialogue:
        glob.append(f"对白：{dialogue}")
    if glob:
        lines.append("【全局设定】")
        lines.extend(glob)
        lines.append("")
    lines.append("【时间轴】")
    for s in ordered_shots(shots):
        t0, t1 = float(s.get("t0") or 0), float(s.get("t1") or 0)
        seg = f"{t0:g}-{t1:g}秒：{str(s.get('desc') or '').strip()}"
        if s.get("camera"):
            seg += f"；镜头：{s['camera']}"
        if s.get("dialogue"):
            seg += f"；对白：{s['dialogue']}"
        if s.get("sfx"):
            seg += f"；音效：{s['sfx']}"
        lines.append(seg + "。")
    lines.append("")
    tail = []
    if constraints:
        tail.append(f"连续性/全局限制：{constraints}")
    if negative:
        tail.append(f"不要出现：{negative}")
    lines.append("【全局补充】")
    lines.append("；".join(tail) if tail else f"全片时长 {float(duration):g} 秒，保持角色、服装、光线与场景连续。")
    return "\n".join(lines).strip()


def ordered_shots(shots: list[dict]) -> list[dict]:
    return sorted(list(shots or []), key=lambda s: (float(s.get("t0") or 0), float(s.get("t1") or 0)))


def validate_video_structure(prompt: str, duration: Optional[float] = None) -> list[dict]:
    """检查结构化视频提示词的段落与时间轴连续性。"""
    out: list[dict] = []
    text = str(prompt or "")
    for sec in ("【一句话概述】", "【时间轴】"):
        if sec not in text:
            out.append(finding(f"structure.missing.{sec.strip('【】')}", f"缺少段落 {sec}", "warn"))
    segs = re.findall(r"(\d+(?:\.\d+)?)\s*[-–~—]\s*(\d+(?:\.\d+)?)\s*秒", text)
    if not segs:
        out.append(finding("structure.no_segments", "时间轴没有可解析的“起-止秒”分段", "warn"))
        return out
    prev_end = 0.0
    for i, (a, b) in enumerate(segs):
        t0, t1 = float(a), float(b)
        if t1 <= t0:
            out.append(finding("structure.segment_reversed", f"第 {i + 1} 段 ({a}-{b}秒) 结束不晚于开始", "error"))
        if i == 0 and t0 > 0.5:
            out.append(finding("structure.gap_start", f"时间轴从 {a} 秒才开始（0 秒起为空）", "warn"))
        elif i > 0 and abs(t0 - prev_end) > 0.5:
            kind = "gap" if t0 > prev_end else "overlap"
            out.append(finding(f"structure.{kind}", f"第 {i + 1} 段时间不连续（上一段止于 {prev_end:g} 秒，本段起于 {t0:g} 秒）", "warn"))
        prev_end = max(prev_end, t1)
    if duration is not None and prev_end + 0.5 < float(duration):
        out.append(finding("structure.short_of_duration", f"时间轴只覆盖到 {prev_end:g} 秒，短于目标时长 {float(duration):g} 秒", "warn"))
    return out


# --------------------------------------------------------------------------- 失败分诊
def classify_failure(error_text: str) -> dict:
    """把后端错误文本归到失败类别，并给出修复方向（playbook id）。"""
    t = str(error_text or "")
    rules = [
        ("prompt_too_long", r"(InvalidNode|ret\s*=\s*1046|prompt.{0,12}(too long|超长)|token.{0,10}limit)", "超长：压缩提示词后重抽"),
        ("moderation", r"(generation failed|final generation failed|审核|violat|sensitive|content policy|moderation)", "内容审核：按替换建议改措辞，别原样重试"),
        ("rate_limited", r"(rate.?limit|too many requests|\b429\b|并发|quota|积分不足|insufficient)", "限流/额度：降并发、等待后重试"),
        ("timeout", r"(timed? ?out|超时|TimeoutExpired)", "超时：拆短任务或稍后重跑"),
        ("auth", r"(\b401\b|\b403\b|unauthor|forbidden|未登录|not logged in|invalid.{0,8}(token|session)|cookie)", "鉴权：检查登录态/密钥配置"),
        ("unavailable", r"(not configured|未配置|不可执行|no such file|not found|command not found)", "后端不可用：检查命令/配置"),
        ("network", r"(connection|reset|refused|dns|ssl|proxy|unreachable)", "网络：检查连通性/代理后重试"),
    ]
    for cat, pat, hint in rules:
        if re.search(pat, t, re.I):
            return {"category": cat, "hint": hint, "retryable": cat in ("rate_limited", "timeout", "network")}
    return {"category": "unknown", "hint": "未知失败：保留完整日志人工排查，先不要盲目重抽", "retryable": False}


FAILURE_PLAYBOOK = {
    "prompt_too_long": {"symptom": "InvalidNode / ret=1046 / 直接失败", "fix": "把提示词压到预算内（见 prompt_budget），删重复修饰", "retry": "改后重试"},
    "moderation": {"symptom": "generation failed / final generation failed", "fix": "按 lint_prompt 的高风险措辞建议替换，保留其余不变", "retry": "改措辞后重试，勿原样重抽"},
    "rate_limited": {"symptom": "429 / 并发受限 / 额度不足", "fix": "串行提交并退避", "retry": "可重试"},
    "timeout": {"symptom": "超时无产出", "fix": "拆小任务/缩短时长", "retry": "可重试"},
    "auth": {"symptom": "401/403/未登录", "fix": "重新登录或检查密钥配置", "retry": "修正配置后重试"},
    "unavailable": {"symptom": "后端命令不存在/未配置", "fix": "配置 jimeng_cmd 或切其它后端", "retry": "配置后重试"},
    "network": {"symptom": "连接重置/超时/DNS", "fix": "检查网络与代理", "retry": "可重试"},
    "unknown": {"symptom": "其它", "fix": "保留完整 stdout/stderr 排查", "retry": "不建议盲目重试"},
}


__all__ = [
    "PROMPT_BUDGET", "RISKY_PHRASES", "prompt_budget", "lint_prompt", "build_video_prompt", "ordered_shots",
    "validate_video_structure", "classify_failure", "FAILURE_PLAYBOOK",
]