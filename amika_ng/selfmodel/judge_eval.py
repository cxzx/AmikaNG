"""多尝试裁判聚合（clean-room 自研，纯标准库，无第三方 ML 依赖）。

只登记公开思想与链接，不复制第三方源码：

- Kaggle《AIMO 3: LLM as Judge》
  https://www.kaggle.com/code/nahidhossainredom/aimo-3-llm-as-judge
  可复用思想：
  1. 开放式推理用 rubric 三维打分（相关性 / 逻辑严谨 / 连贯推进），而不是只比最终答案；
  2. **代码不交给 LLM 打分**，改用确定性错误惩罚（语法/导入错误轻罚、运行时逻辑错误重罚）；
  3. 低于阈值的长链先过滤（若某答案的所有链都低于阈值则保留最好的一条），再按票数做加权；
  4. 多次尝试快速得到同一答案时可跳过裁判，直接采纳，省掉一次昂贵评分。

- Kaggle《5 Days of AI - Agent Memory》
  https://www.kaggle.com/code/kaggle5daysofai/day-3b-agent-memory
  可复用思想：session（短期）与 memory（长期）分离、显式 ingest、提炼事实而非灌原文、
  reactive 检索（按需）与 proactive 预载（每轮）之间是 token 成本与召回保证的取舍。
  本模块只覆盖前一条（裁判聚合），记忆侧只登记为后续路线。

本模块不做模型调用、不生成分数、不假装已评测：只做「已有裁判分数」的校验、聚合与排序，
输出可直接落盘的审计结构。产品实体仅东方青龙（龙女）。
"""
from __future__ import annotations

import json
import math
from typing import Any, Iterable, Mapping, Optional, Sequence

from .knowledge_eval import normalize_answer

RUBRIC_DIMENSIONS: tuple[str, ...] = ("relevance", "logic", "coherence")
# 自研权重：逻辑严谨性权重最高，相关性次之，连贯推进作为辅助项。
RUBRIC_WEIGHTS: dict[str, float] = {"relevance": 0.25, "logic": 0.55, "coherence": 0.20}

SCORE_MIN = 1.0
SCORE_MAX = 10.0

# 代码错误按类型定权重：语法/导入属可修复的小错，运行时逻辑错误代价更高。
CODE_PENALTY: dict[str, float] = {"syntax": 0.5, "import": 0.5, "runtime": 3.0}
DEFAULT_CODE_PENALTY = 1.0
MAX_CODE_PENALTY = 10.0

DEFAULT_THRESHOLD = 6.0
DEFAULT_VOTE_WEIGHT = 0.05


def _finite_float(value: Any, field: str) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} 不是数值: {value!r}") from exc
    if not math.isfinite(num):
        raise ValueError(f"{field} 必须是有限数值: {value!r}")
    return num


def parse_judge_scores(raw: Any) -> dict[str, float]:
    """校验裁判返回的 rubric 分数。

    接受 dict 或 JSON 字符串；支持 `{"scores": {...}}` 包裹一层。
    三个维度必须齐全，数值会被夹到 [1, 10]；缺维度/非数值/NaN 直接拒绝，
    不允许用默认分掩盖裁判失败。
    """
    if isinstance(raw, Mapping):
        data: Any = dict(raw)
    elif isinstance(raw, (str, bytes)):
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        text = text.strip()
        if not text:
            raise ValueError("裁判结果为空")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise ValueError(f"裁判结果不是合法 JSON: {exc}") from exc
    else:
        raise ValueError(f"裁判结果类型不支持: {type(raw).__name__}")

    if isinstance(data, Mapping) and isinstance(data.get("scores"), Mapping):
        data = data["scores"]
    if not isinstance(data, Mapping):
        raise ValueError("裁判结果必须是对象")

    out: dict[str, float] = {}
    for dim in RUBRIC_DIMENSIONS:
        if dim not in data:
            raise ValueError(f"缺少评分维度: {dim}")
        value = _finite_float(data[dim], dim)
        out[dim] = round(min(SCORE_MAX, max(SCORE_MIN, value)), 4)
    return out


def code_penalty(errors: Any) -> float:
    """把确定性代码错误计数换算成 0–10 的扣分。

    ``errors`` 支持 ``{"runtime": 2, "syntax": 1}`` 或 ``["runtime", "syntax"]``。
    未知类型按 ``DEFAULT_CODE_PENALTY`` 计；结果上限 ``MAX_CODE_PENALTY``。
    """
    counts: dict[str, int] = {}
    if errors is None:
        return 0.0
    if isinstance(errors, Mapping):
        for key, value in errors.items():
            num = _finite_float(value, f"code_errors.{key}")
            if num < 0:
                raise ValueError(f"错误计数不能为负: {key}={value!r}")
            if num:
                counts[str(key)] = counts.get(str(key), 0) + int(num)
    elif isinstance(errors, (list, tuple)):
        for item in errors:
            key = str(item).strip()
            if not key:
                raise ValueError("错误类型不能为空")
            counts[key] = counts.get(key, 0) + 1
    else:
        raise ValueError(f"code_errors 类型不支持: {type(errors).__name__}")

    total = sum(count * CODE_PENALTY.get(kind, DEFAULT_CODE_PENALTY) for kind, count in counts.items())
    return round(min(MAX_CODE_PENALTY, total), 4)


def score_trace(scores: Mapping[str, Any], code_errors: Any = None) -> dict[str, float]:
    """单条推理链的 rubric 加权分与扣分后的最终分（下限 0）。"""
    parsed = parse_judge_scores(dict(scores))
    rubric = sum(RUBRIC_WEIGHTS[dim] * parsed[dim] for dim in RUBRIC_DIMENSIONS)
    penalty = code_penalty(code_errors)
    return {
        "rubric": round(rubric, 4),
        "code_penalty": penalty,
        "final": round(max(0.0, rubric - penalty), 4),
    }


def should_skip_judge(answers: Iterable[Any], *, min_votes: int = 3) -> dict[str, Any]:
    """多次尝试是否已一致到可以不调裁判。

    只有「非空答案数 >= min_votes 且规范化后完全相同」才跳过；
    否则宁可付费评分，也不拿少数派答案冒充共识。
    """
    if min_votes < 1:
        raise ValueError("min_votes 必须 >= 1")
    raws: list[str] = []
    norms: list[str] = []
    for item in answers:
        text = str(item or "").strip()
        if not text:
            continue
        raws.append(text)
        norms.append(normalize_answer(text))
    if not raws or any(not n for n in norms):
        return {"skip": False, "reason": "有效答案不足", "votes": len(raws)}
    if len(raws) < min_votes:
        return {"skip": False, "reason": "票数不足", "votes": len(raws)}
    if len(set(norms)) == 1:
        return {"skip": True, "reason": "多尝试答案一致", "answer": raws[0], "votes": len(raws)}
    return {"skip": False, "reason": "答案不一致", "votes": len(raws)}


def aggregate_traces(
    traces: Iterable[Mapping[str, Any]],
    *,
    threshold: float = DEFAULT_THRESHOLD,
    vote_weight: float = DEFAULT_VOTE_WEIGHT,
) -> dict[str, Any]:
    """按答案分组聚合裁判分数并排序。

    ``traces`` 每条至少含 ``answer``；带 ``scores``（dict/JSON）时参与评分，
    可附 ``code_errors`` 走确定性扣分；``scores`` 缺失或非法则记为未评分，
    不计入分组均分（不猜分）。

    分组规则：
    - 组内低于 ``threshold`` 的链被丢弃；若整组都不达标，只保留最好的一条，
      避免「全部低分就整组消失」；
    - 组均分 = 保留链 final 的算术平均；
    - 排名分 = 组均分 × (1 + vote_weight × log2(保留票数 + 1))，
      票数只做小幅加成，防止靠数量淹没质量；
    - 同分时票多者优先，再按答案字典序，保证结果可复现。
    """
    threshold = _finite_float(threshold, "threshold")
    if not 0.0 <= threshold <= SCORE_MAX:
        raise ValueError(f"threshold 必须在 0–{SCORE_MAX} 之间")
    vote_weight = _finite_float(vote_weight, "vote_weight")
    if vote_weight < 0:
        raise ValueError("vote_weight 不能为负")

    groups: dict[str, dict[str, Any]] = {}
    n_traces = 0
    unjudged = 0
    for idx, trace in enumerate(traces):
        if not isinstance(trace, Mapping):
            raise ValueError(f"第 {idx} 条 trace 不是对象")
        answer = str(trace.get("answer") or "").strip()
        if not answer:
            raise ValueError(f"第 {idx} 条 trace 缺少非空 answer")
        norm = normalize_answer(answer)
        if not norm:
            raise ValueError(f"第 {idx} 条 trace 的 answer 规范化后为空")
        n_traces += 1
        group = groups.setdefault(norm, {"answer": answer, "finals": [], "unjudged": 0, "dropped": 0})
        raw_scores = trace.get("scores")
        if raw_scores is None or raw_scores == "":
            group["unjudged"] += 1
            unjudged += 1
            continue
        try:
            final = score_trace(raw_scores, trace.get("code_errors"))["final"]
        except ValueError:
            group["unjudged"] += 1
            unjudged += 1
            continue
        group["finals"].append(final)

    rows: list[dict[str, Any]] = []
    kept_traces = 0
    dropped_traces = 0
    for norm, group in groups.items():
        finals: list[float] = group["finals"]
        if not finals:
            continue
        above = [s for s in finals if s >= threshold]
        if above:
            kept = above
            group["dropped"] = len(finals) - len(above)
        else:
            kept = [max(finals)]
            group["dropped"] = len(finals) - 1
        dropped_traces += group["dropped"]
        kept_traces += len(kept)
        mean = sum(kept) / len(kept)
        votes = len(kept)
        rows.append({
            "answer": group["answer"],
            "normalized": norm,
            "votes": votes,
            "unjudged": group["unjudged"],
            "dropped": group["dropped"],
            "mean": round(mean, 4),
            "best": round(max(kept), 4),
            "rank_score": round(mean * (1.0 + vote_weight * math.log2(votes + 1)), 4),
        })

    rows.sort(key=lambda r: (-r["rank_score"], -r["votes"], r["normalized"]))
    return {
        "n_traces": n_traces,
        "n_answers": len(rows),
        "kept_traces": kept_traces,
        "dropped_traces": dropped_traces,
        "unjudged_traces": unjudged,
        "threshold": threshold,
        "vote_weight": vote_weight,
        "groups": rows,
        "top": rows[0] if rows else None,
    }