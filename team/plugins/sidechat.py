"""侧边对话：从某条产出开一条分支继续问，分支独立存档，结论可回收主线。

场景：主线跑到一半冒出一个岔问题（“这个字段到底谁在用”），不该劫持主任务，
就开分支问清楚，把结论写回主线证据里。
"""
from __future__ import annotations

import json
import re
import sys
import time
from pathlib import Path

from . import TEAM, cfg, journal

if str(TEAM) not in sys.path:
    sys.path.insert(0, str(TEAM))


def _dir() -> Path:
    d = cfg("sidechat").get("dir") or "team\\sidechat"
    p = Path(d)
    if not p.is_absolute():
        p = TEAM.parent / d.replace("team/", "").replace("team\\", "")
    p.mkdir(parents=True, exist_ok=True)
    return p


def branch(source_text: str, question: str, model: str = "", tag: str = "side") -> dict:
    """以 source_text 为背景开分支问一句，落盘并返回结论文本。"""
    import orchestrator as o

    c = cfg("sidechat")
    d = _dir()
    stamp = time.strftime("%Y%m%d-%H%M%S")
    slug = re.sub(r"[^0-9a-zA-Z一-龥]+", "_", tag)[:24] or "side"
    path = d / f"{stamp}-{slug}.md"

    mdl = model or "claude-opus-5.5"
    msgs = [
        {"role": "system", "content": "你在青龙研发组的侧边对话里，只回答被问到的那个岔问题，"
                                      "给结论 + 依据，别重复主线内容。"},
        {"role": "user", "content": f"【主线上下文】\n{source_text[:6000]}\n\n【岔问题】\n{question}"},
    ]
    t0 = time.time()
    try:
        answer = o.call_model(mdl, msgs, max_tokens=800, timeout=180, member="plugin-sidechat", tag=tag)
        err = ""
    except Exception as exc:  # noqa: BLE001
        answer, err = "", f"{type(exc).__name__}: {exc}"[:200]
        mdl = ""

    body = (f"# 侧边对话 · {tag}\n\n- 时间：{time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"- 模型：{mdl or '（失败）'}\n- 耗时：{round(time.time()-t0,1)}s\n\n"
            f"## 岔问题\n{question}\n\n## 结论\n{answer or ('失败：' + err)}\n\n"
            f"## 主线上下文（截断）\n```\n{source_text[:3000]}\n```\n")
    path.write_text(body, encoding="utf-8")
    journal("sidechat", tag=tag, model=mdl or None, ok=bool(answer), path=str(path))

    # 分支过多时清最旧的
    keep = int(c.get("max_branches") or 300)
    files = sorted(d.glob("*.md"), key=lambda p: p.stat().st_mtime)
    for old in files[:-keep]:
        try:
            old.unlink()
        except Exception:  # noqa: BLE001
            pass
    if not answer:
        raise RuntimeError(err or "侧边对话生成失败")
    return {"path": str(path), "model": mdl, "seconds": round(time.time() - t0, 1), "answer": answer}


def list_branches(limit: int = 20) -> list[dict]:
    d = _dir()
    out = []
    for p in sorted(d.glob("*.md"), key=lambda x: x.stat().st_mtime, reverse=True)[:limit]:
        head = p.read_text(encoding="utf-8", errors="replace")[:400]
        q = ""
        m = re.search(r"## 岔问题\n(.+)", head)
        if m:
            q = m.group(1).strip()
        out.append({"file": p.name, "question": q, "mtime": int(p.stat().st_mtime)})
    return out