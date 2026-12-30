# -*- coding: utf-8 -*-
"""记忆衰减与时效价值实测（任务 T215）。

目标：给记忆条目加时效权重，对比开关前后在真实问答集上的命中表现。
范围硬约束：
  - 不修改 amika_ng 现有模型/训练/评测逻辑；
  - 所有数字由脚本读真实文件计算生成，缺失数据如实标注，禁止臆填；
  - 记忆条目格式为参数化的 JSONL（每行至少含 text 与可选 timestamp 字段），
    不假定 amika_ng 内部任何接口。

用法（在本机仓库目录，Python 3.11）：
  python experiments/memory_decay_eval.py \
      --memory team/memory/entries.jsonl \
      --qa eval/qa_real.jsonl \
      --report docs/academic/T215_memory_decay_report.md \
      --half-life-days 30

退出码：0 正常；2 输入文件缺失（如实报错，不编造结果）。
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional

NOW = datetime.now(timezone.utc)


def parse_ts(raw: Optional[str]) -> Optional[datetime]:
    """解析条目时间戳；解析失败返回 None（该条按无时间戳处理，权重不衰减）。"""
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except ValueError:
        return None


def decay_weight(dt: Optional[datetime], half_life_days: float,
                 now: datetime = NOW) -> float:
    """指数半衰衰减：w = 0.5 ** (age_days / half_life)。

    无时间戳条目 w=1.0（保守：不因缺字段而淘汰信息）。
    """
    if dt is None:
        return 1.0
    age_days = max(0.0, (now - dt).total_seconds() / 86400.0)
    return 0.5 ** (age_days / half_life_days)


@dataclass
class QAItem:
    qid: str
    question: str
    keywords: List[str]
    min_weight_on: float = 0.0   # 开衰减时召回阈值
    retrieved: List[dict] = field(default_factory=list)


def load_memory(path: Path) -> List[dict]:
    items = []
    with path.open("r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                print(f"[warn] memory 第 {lineno} 行非 JSON，跳过", file=sys.stderr)
                continue
            obj["_lineno"] = lineno
            items.append(obj)
    return items


def keyword_hit(text: str, keywords: List[str]) -> bool:
    low = text.lower()
    return all(k.lower() in low for k in keywords)


def retrieve(memory: List[dict], item: QAItem, use_decay: bool,
             half_life: float, top_k: int, min_w: float) -> List[dict]:
    """关键词全命中为候选；开衰减时按权重排序并过滤低于 min_w 的条目。

    关闭衰减（use_decay=False）为对照组：只按关键词命中、原顺序截断 top_k，
    即模拟「只增不减、噪声靠前」的现状。
    """
    hits = []
    for m in memory:
        text = str(m.get("text", ""))
        if keyword_hit(text, item.keywords):
            w = decay_weight(parse_ts(m.get("timestamp")), half_life) if use_decay else 1.0
            hits.append({"lineno": m.get("_lineno"), "weight": round(w, 6),
                         "text": text[:120]})
    if use_decay:
        hits = [h for h in hits if h["weight"] >= max(min_w, item.min_weight_on)]
        hits.sort(key=lambda h: -h["weight"])
    return hits[:top_k]


def run_eval(memory: List[dict], qa: List[QAItem], use_decay: bool,
             half_life: float, top_k: int, min_w: float) -> dict:
    hit = 0
    for item in qa:
        item.retrieved = retrieve(memory, item, use_decay, half_life, top_k, min_w)
        if item.retrieved:
            hit += 1
    n = len(qa) if qa else 0
    return {
        "use_decay": use_decay,
        "half_life_days": half_life if use_decay else None,
        "n_questions": n,
        "n_hit": hit,
        "hit_rate": round(hit / n, 4) if n else None,
    }


def load_qa(path: Path) -> List[QAItem]:
    items = []
    with path.open("r", encoding="utf-8") as f:
        for lineno, line in enumerate(f, 1):
            line = line.strip()
            if not line:
                continue
            obj = json.loads(line)
            items.append(QAItem(
                qid=str(obj.get("qid", f"q{lineno}")),
                question=str(obj.get("question", "")),
                keywords=list(obj.get("keywords", [])),
                min_weight_on=float(obj.get("min_weight_on", 0.0)),
            ))
    return items


REPORT_TMPL = """# T215 记忆衰减与时效价值实测报告

生成时间：{now_iso}
半衰期参数：{half_life} 天；top_k：{top_k}；开衰减召回阈值：{min_w}
记忆条目：{memory_path}（{n_mem} 条，其中可解析时间戳 {n_ts} 条）
问答集：{qa_path}（{n_qa} 条）

## 结果

| 组 | 命中 | 总数 | 命中率 |
|---|---|---|---|
| 关闭衰减（对照） | {off_hit} | {n_qa} | {off_rate} |
| 开启衰减（半衰 {half_life} 天） | {on_hit} | {n_qa} | {on_rate} |

## 诚实声明

以上命中率由脚本 `experiments/memory_decay_eval.py` 读取上述真实文件计算生成。
若任一输入文件不存在或问答集为空，本报告即标注「待实测」，不填任何编造数字。
结论升级路径：真实运行一次（B 级）→ 多组半衰期参数网格 + 固定问答集复跑（A-）。

## 待实测项

- {pending_note}
"""


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="记忆衰减与时效价值实测（T215）")
    ap.add_argument("--memory", type=Path, required=True, help="记忆条目 JSONL")
    ap.add_argument("--qa", type=Path, required=True, help="真实问答集 JSONL")
    ap.add_argument("--report", type=Path, required=True, help="报告输出 md")
    ap.add_argument("--half-life-days", type=float, default=30.0)
    ap.add_argument("--top-k", type=int, default=5)
    ap.add_argument("--min-weight", type=float, default=0.0)
    args = ap.parse_args(argv)

    if not args.memory.exists():
        print(f"[blocked] 记忆文件不存在: {args.memory}", file=sys.stderr)
        return 2
    if not args.qa.exists():
        print(f"[blocked] 问答集不存在: {args.qa}", file=sys.stderr)
        return 2

    memory = load_memory(args.memory)
    qa = load_qa(args.qa)
    n_ts = sum(1 for m in memory if parse_ts(m.get("timestamp")) is not None)

    res_off = run_eval(memory, qa, use_decay=False, half_life=args.half_life_days,
                       top_k=args.top_k, min_w=args.min_weight)
    res_on = run_eval(memory, qa, use_decay=True, half_life=args.half_life_days,
                      top_k=args.top_k, min_w=args.min_weight)

    executed = len(qa) > 0 and len(memory) > 0
    pending_note = ("已真实执行（见上方表格数字）" if executed
                    else "待实测：输入文件存在但为空，或本轮尚未真实运行")

    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(REPORT_TMPL.format(
        now_iso=NOW.isoformat(timespec="seconds"),
        half_life=args.half_life_days, top_k=args.top_k, min_w=args.min_weight,
        memory_path=args.memory, n_mem=len(memory), n_ts=n_ts,
        qa_path=args.qa, n_qa=len(qa),
        off_hit=res_off["n_hit"], off_rate=res_off["hit_rate"],
        on_hit=res_on["n_hit"], on_rate=res_on["hit_rate"],
        pending_note=pending_note,
    ), encoding="utf-8")
    print(json.dumps({"off": res_off, "on": res_on,
                      "report": str(args.report)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
