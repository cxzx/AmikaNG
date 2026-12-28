"""OAR 子智能体：把一个大活拆给若干个一次性子智能体并行做，父任务只收结论。

和花名册成员的区别：子智能体是**一次性的**，不回写记忆、不进编制、不占模型位，
干完就销毁；深度和并发由插件配置（max_depth / max_children）卡死，避免无限递归。
"""
from __future__ import annotations

import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor

from . import TEAM, cfg, journal

if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


def _call(model: str, messages: list[dict], max_tokens: int, timeout: int, member: str, tag: str) -> str:
    import orchestrator as o  # 延迟导入：避免循环依赖

    return o.call_model(model, messages, max_tokens=max_tokens, timeout=timeout,
                        member=member, tag=tag)


def plan(task: str, max_children: int, model: str, timeout: int) -> list[str]:
    """让父模型把任务拆成不超过 N 个子问题；拆不出来就原样一条。"""
    ask = (
        f"把下面这个任务拆成不超过 {max_children} 个子任务，交给并行的一次性子智能体去做。\n"
        "只输出 JSON 数组，元素是字符串，每条一句、可独立执行，不要解释、不要编号。\n\n"
        f"任务：{task}"
    )
    try:
        raw = _call(model, [{"role": "user", "content": ask}], 400, timeout, "plugin-subagent", "subagent-plan")
    except Exception:  # noqa: BLE001  拆不动就整条交给一个子智能体
        return [task]
    m = re.search(r"\[.*\]", raw, re.S)
    if not m:
        return [task]
    try:
        items = json.loads(m.group(0))
    except Exception:  # noqa: BLE001
        return [task]
    items = [str(x).strip() for x in items if str(x).strip()]
    return items[:max_children] or [task]


def run(task: str, subtasks: list[str] | None = None, depth: int = 0,
        tag: str = "subagent") -> dict:
    """执行一轮子智能体。返回 {task, model, children:[{prompt, seconds, chars, text|error}]}。"""
    c = cfg("oar_subagent")
    max_depth = int(c.get("max_depth") or 2)
    max_children = int(c.get("max_children") or 4)
    model = str(c.get("model") or "deepseek-local-1")
    fallback = str(c.get("fallback_model") or "")
    timeout = int(c.get("timeout_s") or 180)
    max_out = int(c.get("max_out_tokens") or 320)

    if depth >= max_depth:
        raise RuntimeError(f"子智能体递归已到上限 depth={depth} >= max_depth={max_depth}")

    jobs = subtasks[:max_children] if subtasks else plan(task, max_children, model, timeout)
    journal("subagent_start", task=task[:100], children=len(jobs), model=model, depth=depth)

    def _one(prompt: str) -> dict:
        t0 = time.time()
        msgs = [
            {"role": "system", "content": f"你是青龙研发组的临时子智能体。父任务：{task[:300]}。"
                                          "只交结论，别复述要求，别写过程。"},
            {"role": "user", "content": prompt},
        ]
        for m in (model, fallback):
            if not m:
                continue
            try:
                text = _call(m, msgs, max_out, timeout, "plugin-subagent", f"{tag}-child")
                return {"prompt": prompt, "model": m, "seconds": round(time.time() - t0, 1),
                        "chars": len(text), "text": text}
            except Exception as exc:  # noqa: BLE001
                err = f"{type(exc).__name__}: {exc}"[:160]
        return {"prompt": prompt, "model": model, "seconds": round(time.time() - t0, 1),
                "chars": 0, "error": err}

    with ThreadPoolExecutor(max_workers=min(len(jobs), max_children) or 1) as pool:
        children = list(pool.map(_one, jobs))

    ok = [x for x in children if x.get("text")]
    journal("subagent_done", task=task[:100], ok=len(ok), failed=len(children) - len(ok),
            seconds=round(sum(x.get("seconds") or 0 for x in children), 1))
    return {"task": task, "model": model, "depth": depth, "children": children,
            "ok": len(ok), "failed": len(children) - len(ok)}


def digest(result: dict) -> str:
    """把子智能体结果压成父任务能直接用的一段话。"""
    lines = [f"子智能体 {result['ok']}/{len(result['children'])} 成功（模型 {result['model']}）"]
    for i, ch in enumerate(result["children"], 1):
        body = (ch.get("text") or ch.get("error") or "").strip().replace("\n", " ")
        lines.append(f"{i}. [{ch.get('seconds')}s] {ch['prompt'][:40]} → {body[:180]}")
    return "\n".join(lines)