# -*- coding: utf-8 -*-
"""任务执行轨迹（trace）落盘与导出（T542）。

为什么要有它：`amika_ng.selfmodel.trace_eval` 只能评「已经跑出来的轨迹」，
在没有真实 trace 之前，评测体系只是空转。本模块负责把一次真实执行
（真实工具调用 + 真实模型回复 + 真实延迟/用量）落成可复盘的文件，
并导出成 trace_eval 直接能吃的 `{id: {response, tool_calls}}` 结构。

落盘布局：
    team/traces/<YYYYMMDD>/<case_id>-<HHMMSS>-<pid>.jsonl   事件流（一行一事件）
    team/traces/index.jsonl                                 每条 trace 一行的索引
    team/traces/latest_traces.json                          每个 case 最新一条的评测视图

约束：
  * 只记录真实发生的事：工具没调用就不写 tool_calls，模型没回就不编 response；
  * 写入复用 journal_io（加锁 + 原子行），多进程同时落 trace 不会写坏；
  * 不落任何凭据（API key / token / 密码），只落模型名与用量。
"""
from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

# 保证同目录下 journal_io 可导入（脚本方式运行时不依赖 cwd）
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import journal_io  # noqa: E402

TRACES = HERE / "traces"
INDEX = TRACES / "index.jsonl"
LATEST = TRACES / "latest_traces.json"

# 当前正在记录的任务（供 call_model 等深层函数自动登记模型输出）
_CURRENT: "Recorder | None" = None


def set_current(rec: "Recorder | None") -> None:
    global _CURRENT
    _CURRENT = rec


def get_current() -> "Recorder | None":
    return _CURRENT


def _now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


class Recorder:
    """一次任务执行的记录器。用法：

        with Recorder("ops_journal_health", task="T542", owner="yazhou") as rec:
            rec.tool("board_stats", {}, ok=True, detail="pending=115")
            text = call_model(...)
            rec.model(text, usage={"prompt_tokens": 900, "completion_tokens": 300})
            rec.finish(response=text)
    """

    def __init__(
        self,
        case_id: str,
        *,
        task: str = "",
        owner: str = "",
        model: str = "",
        trace_dir: Path | str = TRACES,
        note: str = "",
    ) -> None:
        self.case_id = str(case_id)
        self.task = task
        self.owner = owner
        self.model_name = model
        self.note = note
        self.dir = Path(trace_dir)
        self.started = time.monotonic()
        self.t0 = _now()
        stamp = datetime.now().strftime("%H%M%S")
        self.path = self.dir / datetime.now().strftime("%Y%m%d") / f"{self.case_id}-{stamp}-{os.getpid()}.jsonl"
        self.tool_calls: list[dict] = []
        self.response: str | None = None
        self.metrics: dict[str, Any] = {"tools": 0, "model_calls": 0, "prompt_tokens": 0, "completion_tokens": 0}
        self._closed = False

    # ---------------------------------------------------------------- 内部
    def _emit(self, kind: str, **payload: Any) -> None:
        journal_io.append(self.path, event=kind, case=self.case_id, **payload)

    # ---------------------------------------------------------------- 记录
    def tool(
        self,
        name: str,
        args: Any = None,
        *,
        ok: bool = True,
        detail: Any = None,
        latency_ms: int | None = None,
    ) -> None:
        """记录一次真实工具调用。args 参与轨迹比对，务必传真实参数。"""
        call = {"name": str(name), "args": args if args is not None else {}}
        self.tool_calls.append(call)
        self.metrics["tools"] += 1
        self._emit("tool", call=call, ok=bool(ok), detail=detail, latency_ms=latency_ms)

    def model(self, text: str, *, usage: dict | None = None, latency_ms: int | None = None, model: str = "") -> None:
        """记录一次真实模型调用（回复正文 + 用量 + 延迟）。"""
        self.metrics["model_calls"] += 1
        u = usage or {}
        self.metrics["prompt_tokens"] += int(u.get("prompt_tokens") or 0)
        self.metrics["completion_tokens"] += int(u.get("completion_tokens") or 0)
        self.response = str(text)
        # 正文单独落一份，避免每行事件都重复整段回复
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.with_suffix(".response.txt").write_text(self.response, encoding="utf-8")
        except OSError:
            pass
        self._emit(
            "model",
            model=model or self.model_name,
            chars=len(self.response),
            usage=u,
            latency_ms=latency_ms,
        )

    def error(self, where: str, message: str) -> None:
        self._emit("error", where=where, message=str(message)[:500])

    def finish(self, response: str | None = None) -> dict:
        """收尾：写 trace 索引 + 刷新评测视图，返回本条 trace 的摘要。"""
        if response is not None:
            self.response = str(response)
        if self._closed:
            return self.summary()
        self._closed = True
        self.metrics["wall_ms"] = int((time.monotonic() - self.started) * 1000)
        self._emit(
            "end",
            tool_calls=self.tool_calls,
            response_chars=len(self.response or ""),
            metrics=self.metrics,
            finished_at=_now(),
        )
        row = {
            "ts": self.t0,
            "case": self.case_id,
            "task": self.task,
            "owner": self.owner,
            "model": self.model_name,
            "trace_path": str(self.path),
            "tools": [c["name"] for c in self.tool_calls],
            "response_chars": len(self.response or ""),
            "metrics": self.metrics,
            "note": self.note,
        }
        journal_io.append(INDEX, event="trace", **row)
        export_traces(self.dir)
        return self.summary()

    def summary(self) -> dict:
        return {
            "case": self.case_id,
            "path": str(self.path),
            "tools": [c["name"] for c in self.tool_calls],
            "response_chars": len(self.response or ""),
            "metrics": dict(self.metrics),
        }

    # ---------------------------------------------------------------- 上下文
    def __enter__(self) -> "Recorder":
        self._emit("start", task=self.task, owner=self.owner, model=self.model_name, note=self.note)
        return self

    def __exit__(self, exc_type, exc, tb) -> bool:
        if exc is not None:
            self.error("context", f"{exc_type.__name__}: {exc}")
        self.finish()
        return False  # 不吞异常


def _last_end_event(path: Path) -> dict | None:
    """取一条 trace 文件里最后一条 end 事件（含完整 tool_calls / response 长度）。"""
    last = None
    for ev in journal_io.iter_events(path):
        if ev.get("event") == "end":
            last = ev
    return last


def export_traces(trace_dir: Path | str = TRACES) -> dict:
    """把 traces 目录里每个 case 的最新一次执行导出成 trace_eval 的输入结构。"""
    d = Path(trace_dir)
    out: dict[str, dict] = {}
    for f in sorted(d.glob("*/*.jsonl")):
        if f.name.endswith(".jsonl") and ".spill." in f.name:
            continue
        end = _last_end_event(f)
        if not end:
            continue
        # response 正文从 model 事件里取（end 只存长度）
        text = ""
        model_name = ""
        usage: dict = {}
        for ev in journal_io.iter_events(f):
            if ev.get("event") == "model":
                model_name = ev.get("model") or model_name
                usage = ev.get("usage") or usage
        # model 事件不带正文（避免 trace 文件过大时正文重复），正文单独落 response.jsonl 同目录
        resp_file = f.with_suffix(".response.txt")
        if resp_file.exists():
            text = resp_file.read_text(encoding="utf-8")
        case = str(end.get("case") or f.name.split("-")[0])
        record = {
            "case_id": case,
            "path": str(f),
            "tool_calls": end.get("tool_calls") or [],
            "response": text,
            "metrics": end.get("metrics") or {},
            "model": model_name,
            "usage": usage,
            "mtime": f.stat().st_mtime,
        }
        prev = out.get(case)
        if prev is None or record["mtime"] >= prev["mtime"]:
            out[case] = record
    payload = {
        "generated_at": _now(),
        "traces": {k: {kk: vv for kk, vv in v.items() if kk != "mtime"} for k, v in out.items()},
    }
    d.mkdir(parents=True, exist_ok=True)
    (d / "latest_traces.json").write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return payload


def load_traces(trace_dir: Path | str = TRACES) -> dict[str, dict]:
    p = Path(trace_dir) / "latest_traces.json"
    if not p.exists():
        return export_traces(trace_dir)["traces"]
    return json.loads(p.read_text(encoding="utf-8")).get("traces", {})


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    action = argv[0] if argv else "summary"
    if action == "export":
        payload = export_traces()
        print(json.dumps({"cases": list(payload["traces"]), "count": len(payload["traces"])}, ensure_ascii=False))
        return 0
    traces = load_traces()
    if not traces:
        print("还没有任何 trace（先跑 trace_probe.py 或让 orchestrator 收工前落一条）")
        return 1
    for cid, t in traces.items():
        print(f"{cid}: tools={[c.get('name') for c in t.get('tool_calls') or []]} "
              f"response_chars={len(t.get('response') or '')} metrics={t.get('metrics')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())