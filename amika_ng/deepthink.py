"""AmikaNG 正常模式深度思考（0.24.0 自研推理编排，纯标准库）。

目标：在「正常桌面模式」下，模型不只是一次性回答，而是按需进行多阶段推理：
  规划（拆解问题/列约束/找误区）→ 推演（逐步求解）→ 审查（检查漏洞并修订）→ 最终整理。
不依赖任何第三方库；后端可以是 ProviderRouter、AmikaBrain、自研模型后端或任意
提供 `.chat(messages, max_tokens=..., temperature=...)` 的对象，测试也可注入 chat_fn。

配置（config.json）::

    "thinking": {
      "enabled": true,
      "mode": "auto",          # auto: 复杂问题自动深度思考；deep/on: 总是；off: 关闭
      "passes": 3,             # 2=规划+推演；3=+审查；4=+最终整理
      "max_tokens": 768,
      "show_stages": false     # CLI/调试时输出各阶段摘要
    }
"""
from __future__ import annotations

import re
import time
from typing import Any, Callable, Optional

DEFAULT_THINKING = {
    "enabled": True,
    "mode": "auto",
    "passes": 3,
    "max_tokens": 768,
    "temperature": 0.3,
    "show_stages": False,
}

_COMPLEX_HINTS = (
    "为什么", "如何", "怎么", "怎样", "分析", "比较", "对比", "设计", "规划", "方案",
    "证明", "推导", "计算", "解释", "原理", "区别", "优缺点", "优化", "架构", "调试",
    "代码", "报错", "修复", "原因", "步骤", "评估", "推理", "总结", "论文", "策略",
    "why", "how", "compare", "design", "plan", "analyze", "debug", "explain", "reason",
    "prove", "derive", "optimize", "architecture", "difference", "evaluate", "strategy",
)


def thinking_cfg(config: Optional[dict] = None) -> dict:
    cfg = dict(DEFAULT_THINKING)
    if isinstance(config, dict):
        sub = config.get("thinking") or config.get("deepthink") or config.get("deep_think") or {}
        if isinstance(sub, dict):
            cfg.update({k: v for k, v in sub.items() if v is not None})
    # 环境变量可临时覆盖（便于脚本/测试）
    import os
    env = os.environ.get("AMIKA_THINKING_MODE")
    if env:
        cfg["mode"] = env
    return cfg


def _mode(config: Optional[dict], override: Optional[str] = None) -> str:
    m = str(override or thinking_cfg(config).get("mode") or "auto").strip().lower()
    if m in ("on", "true", "1", "always", "deep"):
        return "deep"
    if m in ("off", "false", "0", "none", "quick"):
        return "off"
    return "auto"


def should_deep_think(text: str, config: Optional[dict] = None, *, mode_override: Optional[str] = None) -> bool:
    """判断一条正常模式输入是否需要走深度思考。"""
    cfg = thinking_cfg(config)
    if not cfg.get("enabled", True):
        return False
    m = _mode(config, mode_override)
    if m == "deep":
        return True
    if m == "off":
        return False
    t = str(text or "").strip()
    if len(t) < 12:
        return False
    low = t.lower()
    if any(h in low for h in _COMPLEX_HINTS):
        return True
    if len(t) >= 40 or t.count("?") + t.count("？") >= 2 or "\n" in t:
        return True
    return False


def _norm_result(res: Any) -> tuple[str, str]:
    if res is None:
        return "", ""
    if isinstance(res, str):
        return res.strip(), ""
    content = getattr(res, "content", None)
    if content is None and isinstance(res, dict):
        content = res.get("content") or res.get("text") or res.get("answer")
    model = getattr(res, "model", "") or (res.get("model", "") if isinstance(res, dict) else "")
    return str(content or "").strip(), str(model or "")


def _call_backend(backend: Any, chat_fn: Optional[Callable], messages: list[dict], *,
                  max_tokens: int, temperature: float) -> tuple[str, str]:
    if chat_fn is not None:
        try:
            res = chat_fn(messages, max_tokens=max_tokens, temperature=temperature)
        except TypeError:
            res = chat_fn(messages)
    elif backend is not None:
        res = backend.chat(messages, max_tokens=max_tokens, temperature=temperature)
    else:
        raise RuntimeError("deep_think 需要 backend 或 chat_fn")
    return _norm_result(res)


def _clean_answer(text: str) -> str:
    t = str(text or "").strip()
    t = re.sub(r"^(?:最终答案|最终回答|答案|Answer)\s*[:：]\s*", "", t, flags=re.I).strip()
    return t


def run_deep_think(question: str, *, config: Optional[dict] = None, backend: Any = None,
                   chat_fn: Optional[Callable] = None, base_messages: Optional[list[dict]] = None,
                   system: Optional[str] = None, depth: Optional[int] = None,
                   temperature: Optional[float] = None, show_stages: Optional[bool] = None,
                   on_stage: Optional[Callable[[dict], None]] = None) -> dict:
    """执行多阶段深度思考并返回最终答案与阶段记录。

    base_messages 可传入已有系统提示/记忆/附件/历史；每个阶段只追加本轮推理指令。
    """
    q = str(question or "").strip()
    if not q:
        return {"ok": False, "error": "问题为空", "answer": "", "deep": True, "stages": []}
    cfg = thinking_cfg(config)
    passes = int(depth if depth is not None else (cfg.get("passes") or 3))
    passes = max(1, min(4, passes))
    max_tokens = max(64, int(cfg.get("max_tokens") or 768))
    temp = float(cfg.get("temperature", 0.3) if temperature is None else temperature)
    want_stages = bool(cfg.get("show_stages")) if show_stages is None else bool(show_stages)
    if chat_fn is None and backend is None:
        return {"ok": False, "error": "没有可用的推理后端（backend/chat_fn）", "answer": "",
                "deep": True, "passes": passes, "stages": []}
    base: list[dict] = []
    if isinstance(base_messages, list):
        base.extend(base_messages)
    if system:
        base.insert(0, {"role": "system", "content": str(system)})
    stages: list[dict] = []
    answer = ""
    model = ""

    def stage_call(name: str, instruction: str, *, token_budget: Optional[int] = None) -> str:
        nonlocal answer, model
        msgs = list(base) + [{"role": "user", "content": instruction}]
        t0 = time.time()
        rec: dict[str, Any] = {"stage": name, "ok": False, "elapsed_ms": 0, "model": ""}
        try:
            out, mdl = _call_backend(backend, chat_fn, msgs, max_tokens=int(token_budget or max_tokens),
                                     temperature=temp)
            rec.update({"ok": bool(out), "chars": len(out), "model": mdl,
                        "elapsed_ms": int((time.time() - t0) * 1000)})
            if out:
                answer = out
                if mdl:
                    model = mdl
            if want_stages and out:
                rec["content"] = out
        except Exception as exc:
            rec.update({"ok": False, "error": f"{type(exc).__name__}: {exc}",
                        "elapsed_ms": int((time.time() - t0) * 1000)})
        stages.append(rec)
        if on_stage:
            try:
                on_stage(rec)
            except Exception:
                pass
        return out if rec["ok"] else ""

    # Stage 1: 规划（passes >= 2 时）；passes==1 直接求解
    plan = ""
    if passes >= 2:
        plan_budget = min(max_tokens, max(192, max_tokens // 2))
        plan_instruction = (
            "请先不要急着下结论，对下面的问题做深度思考规划：\n"
            "1) 明确目标、约束条件和关键未知量；2) 拆成可验证的子问题/步骤；"
            "3) 指出最容易出错的误区或需要核验的假设。\n"
            "只输出简洁的思考规划（150 字以内），不要编造事实。\n\n"
            f"问题：{q}"
        )
        plan = stage_call("plan", plan_instruction, token_budget=plan_budget)

    # Stage 2: 推演/求解
    if passes == 1:
        solve_instruction = (
            "请深度思考后回答下面的问题：先理清关键点，再逐步推演，"
            "最后给出清晰、可靠、可直接使用的答案。\n\n"
            f"问题：{q}"
        )
    else:
        solve_instruction = (
            "请依据下面的思考规划，逐步推演并给出可靠解答。关键步骤说明理由；"
            "涉及数值、事实或代码时说明如何验证；不确定的地方明确标注。\n\n"
            f"问题：{q}\n\n思考规划：\n{plan or '（规划阶段未返回内容，请自行规划）'}"
        )
    draft = stage_call("solve", solve_instruction)
    if not draft and plan:
        draft = plan
    answer = draft

    # Stage 3: 审查与修订
    if passes >= 3 and draft:
        verify_instruction = (
            "请严格审查下面的候选解答：检查逻辑漏洞、事实错误、遗漏条件、边界情况和过度推断；"
            "发现错误就修正，保留正确部分，最后输出修订后的最终答案。\n\n"
            f"问题：{q}\n\n候选解答：\n{draft}"
        )
        revised = stage_call("verify", verify_instruction)
        if revised:
            draft = revised
            answer = revised
        else:
            answer = draft

    # Stage 4: 最终整理
    if passes >= 4 and answer:
        final_instruction = (
            "请把下面的答案整理成清晰、直接、可执行的最终回答：保留关键结论和必要步骤，"
            "删除重复和无关内容，不要引入未经核实的新事实。\n\n"
            f"问题：{q}\n\n答案：\n{answer}"
        )
        polished = stage_call("finalize", final_instruction)
        if polished:
            answer = polished

    final = _clean_answer(answer)
    ok = bool(final)
    out = {
        "ok": ok, "answer": final, "model": model, "deep": True, "mode": "deep",
        "passes": passes, "stages": stages,
        "summary": {"total_ms": sum(int(s.get("elapsed_ms") or 0) for s in stages),
                    "stage_count": len(stages),
                    "completed": [s.get("stage") for s in stages if s.get("ok")]},
        "error": None if ok else (stages[-1].get("error") if stages and stages[-1].get("error") else "所有推理阶段均未返回内容"),
    }
    if not want_stages:
        out["stages"] = [{k: v for k, v in s.items() if k != "content"} for s in stages]
    return out


# 语义更直接的别名
deep_think = run_deep_think


def deep_think_status(config: Optional[dict] = None, *, mode_override: Optional[str] = None) -> dict:
    cfg = thinking_cfg(config)
    m = _mode(config, mode_override)
    return {
        "enabled": bool(cfg.get("enabled", True)),
        "mode": m,
        "configured_mode": cfg.get("mode"),
        "passes": max(1, min(4, int(cfg.get("passes") or 3))),
        "max_tokens": int(cfg.get("max_tokens") or 768),
        "normal_mode_default": True,
        "note": "正常模式下自动按需启用深度思考：规划→推演→审查→整理；支持 /深度思考 强制触发",
    }


def format_deep_think_status(st: Optional[dict] = None) -> str:
    st = st or deep_think_status()
    return (f"【Amika 深度思考】启用={st.get('enabled')} · 模式={st.get('mode')} · "
            f"阶段数={st.get('passes')} · 最大输出={st.get('max_tokens')} tokens\n"
            f"{st.get('note', '')}")