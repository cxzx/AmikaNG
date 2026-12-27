# -*- coding: utf-8 -*-
"""真实采集一条任务轨迹（T542 的验收样本）。

为什么单独有这个脚本：团队此前只有 trace 工具和单元测试、没有任何真实 trace，
评测体系处于空转。本脚本跑的是**真实**的三件运维工作（读看板、查 journal 健康、
探网关通道），再把真实结果交给真实模型写简报，全过程落成一条可复盘的 trace，
最后用 `amika_ng.selfmodel.trace_eval` 按 case 打分。

用法：
    python trace_probe.py                       # 默认 kimi 小模型
    python trace_probe.py --model glm-5.3
    python trace_probe.py --collect-only        # 只跑工具，不调模型（省额度）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import journal_io  # noqa: E402
from trace_recorder import Recorder, export_traces  # noqa: E402

AMIKA_REPO = Path(os.environ.get("AMIKA_REPO", r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG"))
JOURNAL = HERE / "logs" / "journal.jsonl"
BOARD = HERE / "board.json"
EVALSET = HERE / "evalsets" / "cases_team_ops.json"
DEFAULT_CASE = "ops_journal_health"


# ---------------------------------------------------------------- 真实工具
def tool_board_stats() -> dict:
    data = json.loads(BOARD.read_text(encoding="utf-8"))
    tasks = data["tasks"] if isinstance(data, dict) and "tasks" in data else data
    counts: dict[str, int] = {}
    for t in tasks:
        st = str(t.get("status") or "?")
        counts[st] = counts.get(st, 0) + 1
    return {"total": len(tasks), "by_status": counts}


def tool_journal_stats() -> dict:
    return journal_io.stats(JOURNAL)


def tool_channel_health() -> dict:
    """打本机网关，返回真实可用性（连不上就如实记 down）。"""
    out: dict = {"base": "http://127.0.0.1:5800", "ok": False}
    for path in ("/v1/status", "/v1/models"):
        try:
            with urllib.request.urlopen(out["base"] + path, timeout=8) as resp:
                body = resp.read(800).decode("utf-8", "replace")
            out.update({"ok": True, "probe": path, "http": resp.status, "snippet": body[:200]})
            break
        except Exception as exc:  # noqa: BLE001
            out.setdefault("errors", []).append(f"{path}: {type(exc).__name__}: {exc}")
    return out


def last_usage(tag: str = "trace_probe") -> dict:
    """从 usage.jsonl 里取本次调用真实记录的 token 用量（没有就返回空）。"""
    p = HERE / "logs" / "usage.jsonl"
    if not p.exists():
        return {}
    last: dict = {}
    for ev in journal_io.iter_events(p):
        if str(ev.get("tag") or "") == tag:
            last = ev
    return {k: last.get(k) for k in ("prompt_tokens", "completion_tokens", "model", "yuan") if k in last}


# ---------------------------------------------------------------- 主流程
def run(model: str, case_id: str, collect_only: bool) -> dict:
    recorded: dict = {}
    with Recorder(case_id, task="T542", owner="yazhou", model=model,
                  note="真实运维采集：看板/日志健康/通道") as rec:
        t0 = time.monotonic()
        board = tool_board_stats()
        rec.tool("board_stats", {}, ok=True, detail=f"total={board['total']}", latency_ms=int((time.monotonic() - t0) * 1000))
        recorded["board"] = board

        t0 = time.monotonic()
        jstats = tool_journal_stats()
        rec.tool("journal_stats", {}, ok=True,
                 detail=f"good={jstats['good']} bad={jstats['bad']} spill={jstats['spill_pending']}",
                 latency_ms=int((time.monotonic() - t0) * 1000))
        recorded["journal"] = jstats

        t0 = time.monotonic()
        chan = tool_channel_health()
        rec.tool("channel_health", {}, ok=bool(chan.get("ok")),
                 detail=f"ok={chan.get('ok')}", latency_ms=int((time.monotonic() - t0) * 1000))
        recorded["channel"] = chan

        if collect_only:
            rec.finish()
            return {"recorder": rec.summary(), "tools": recorded, "model": None}

        import orchestrator as orch  # 复用团队真实的模型调用与用量记账

        prompt = (
            "你是青龙研发组的运维成员（砚舟）。基于下面三项刚刚实测的工具输出，用中文写一段"
            "不超过 200 字的团队运维简报，必须包含 journal 当前可解析行数与坏行数、看板任务总数、"
            "网关是否可用；不要编造数字，不要写客套话。\n\n"
            + json.dumps({
                "board_stats": board,
                "journal_stats": {k: jstats[k] for k in ("good", "bad", "spill_pending")},
                "channel_health": {k: chan.get(k) for k in ("ok", "probe", "http")},
            }, ensure_ascii=False, indent=1)
        )
        t0 = time.monotonic()
        text = orch.call_model(model, [{"role": "user", "content": prompt}],
                               max_tokens=900, temperature=0.3, member="yazhou", tag="trace_probe")
        latency = int((time.monotonic() - t0) * 1000)
        rec.model(text, usage=last_usage("trace_probe"), latency_ms=latency, model=model)
        summary = rec.finish(response=text)
        return {"recorder": summary, "tools": recorded, "model": {"name": model, "latency_ms": latency, "chars": len(text)}}


def score(case_id: str) -> dict:
    """用 trace_eval 按 case 打分（没有 evalset/没有 trace 就如实报缺）。"""
    if str(AMIKA_REPO) not in sys.path:
        sys.path.insert(0, str(AMIKA_REPO))
    from amika_ng.selfmodel import trace_eval  # noqa: PLC0415

    traces = export_traces()["traces"]
    if case_id not in traces:
        return {"verdict": "insufficient", "note": "没有该 case 的 trace"}
    if not EVALSET.exists():
        return {"verdict": "insufficient", "note": f"缺少 evalset：{EVALSET}"}
    cases = json.loads(EVALSET.read_text(encoding="utf-8"))
    cases = cases["cases"] if isinstance(cases, dict) else cases
    results = trace_eval.evaluate(cases, traces)
    return {"summary": trace_eval.aggregate(results), "cases": results}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="真实采集一条团队运维轨迹")
    ap.add_argument("--model", default="kimi-k3.2-flash")
    ap.add_argument("--case", default=DEFAULT_CASE)
    ap.add_argument("--collect-only", action="store_true", help="只跑工具，不调模型")
    ap.add_argument("--no-score", action="store_true")
    args = ap.parse_args(argv)

    out = run(args.model, args.case, args.collect_only)
    print(json.dumps(out, ensure_ascii=False, indent=1))
    if not args.collect_only and not args.no_score:
        print(json.dumps(score(args.case), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())