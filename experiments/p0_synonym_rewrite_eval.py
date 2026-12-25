#!/usr/bin/env python3
"""T232｜L3 同义改写评测（不是删字）。

设计要点：
- 复用 experiments/p0_openset_router.py 的能力注册表与 33 项留出划分，不重训、不改划分。
- 3 类改写：换动词 / 换领域词 / 口语化，每项能力 3 条，共 99 条。
- 只看行为：Top-1 与 Abstain 率；随机种子固定 42。
- 数据泄漏检查：改写题面不得出现在训练集（按归一化文本精确比对）。
- 若同义改写语义不足以唯一确定目标能力，标记 ambiguous=True 并在报告里单列，
  不把歧义题计入 Top-1 分母（避免虚高/虚低）。

用法（本机 Python 3.11）：
  python experiments/p0_synonym_rewrite_eval.py \
      --router experiments/p0_openset_router.py \
      --rewrites experiments/p0_l3_synonym_rewrites.json \
      --out output/t232_l3_synonym_eval.json
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import random
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


def _load_router(path: Path) -> Any:
    """以模块方式加载 openset router 脚本，不假设包结构。"""
    if not path.exists():
        raise FileNotFoundError(f"router 脚本不存在: {path}")
    spec = importlib.util.spec_from_file_location("p0_openset_router", str(path))
    if spec is None or spec.loader is None:
        raise ImportError(f"无法加载模块: {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return mod


def _find_attr(mod: Any, candidates: List[str]) -> Optional[Any]:
    for name in candidates:
        if hasattr(mod, name):
            return getattr(mod, name)
    return None


def _normalize(text: str) -> str:
    return "".join(str(text).split()).lower()


def _load_rewrites(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        raise FileNotFoundError(f"改写题面文件不存在: {path}")
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get("items") if isinstance(data, dict) else data
    if not isinstance(items, list) or not items:
        raise ValueError("改写题面文件为空或格式不对，期望 {'items': [...]}")
    return items


def _leak_check(items: List[Dict[str, Any]], train_texts: List[str]) -> List[str]:
    train_norm = {_normalize(t) for t in train_texts if str(t).strip()}
    leaked = []
    for it in items:
        q = _normalize(it.get("query", ""))
        if q and q in train_norm:
            leaked.append(it.get("id", "?"))
    return leaked


def _resolve_heldout(router: Any) -> Tuple[List[str], List[str]]:
    """尽量从 router 里取 33 项留出能力与训练集文本；取不到就显式 blocked。"""
    heldout = _find_attr(
        router,
        [
            "HELDOUT_CAPABILITIES",
            "HELD_OUT_CAPABILITIES",
            "HELDOUT_ABILITIES",
            "L3_HELDOUT",
        ],
    )
    train_texts = _find_attr(
        router,
        ["TRAIN_TEXTS", "TRAIN_QUERIES", "TRAIN_SAMPLES", "TRAIN_DATA"],
    )
    if heldout is None:
        raise AttributeError(
            "p0_openset_router.py 缺少留出能力注册表符号："
            "HELDOUT_CAPABILITIES / HELD_OUT_CAPABILITIES / HELDOUT_ABILITIES / L3_HELDOUT"
        )
    if train_texts is None:
        raise AttributeError(
            "p0_openset_router.py 缺少训练集文本符号："
            "TRAIN_TEXTS / TRAIN_QUERIES / TRAIN_SAMPLES / TRAIN_DATA"
        )
    # 能力可能是 dict/list[str]
    if isinstance(heldout, dict):
        heldout = list(heldout.keys())
    heldout = [str(x) for x in heldout]
    # 训练文本可能是 dict 列表
    flattened: List[str] = []
    for t in train_texts:
        if isinstance(t, dict):
            flattened.append(str(t.get("text") or t.get("query") or ""))
        else:
            flattened.append(str(t))
    return heldout, [x for x in flattened if x]


def _predict(router: Any, query: str) -> Tuple[str, float]:
    """调用 router 的预测入口，返回 (label, score)。找不到入口就 blocked。"""
    fn = _find_attr(
        router,
        [
            "route",
            "predict",
            "route_query",
            "classify",
            "infer",
        ],
    )
    if fn is None:
        raise AttributeError(
            "p0_openset_router.py 缺少推理入口符号：route / predict / route_query / classify / infer"
        )
    out = fn(query)
    if isinstance(out, tuple) and len(out) >= 2:
        return str(out[0]), float(out[1])
    if isinstance(out, dict):
        return str(out.get("label", "")), float(out.get("score", 0.0))
    return str(out), 1.0


def evaluate(
    router_path: Path,
    rewrites_path: Path,
    seed: int = 42,
) -> Dict[str, Any]:
    random.seed(seed)
    router = _load_router(router_path)
    heldout, train_texts = _resolve_heldout(router)
    items = _load_rewrites(rewrites_path)

    leaked = _leak_check(items, train_texts)

    per_type: Dict[str, Dict[str, Any]] = {}
    ambiguous_ids = []
    total = 0
    correct = 0
    abstain = 0
    scored = 0

    for it in items:
        q = it.get("query", "")
        gold = it.get("capability", "")
        rtype = it.get("rewrite_type", "unknown")
        ambiguous = bool(it.get("ambiguous", False))
        total += 1
        if ambiguous:
            ambiguous_ids.append(it.get("id", "?"))
            continue
        scored += 1
        try:
            label, _score = _predict(router, q)
        except Exception as exc:  # noqa: BLE001
            per_type.setdefault(rtype, {"n": 0, "correct": 0, "abstain": 0, "error": 0})
            per_type[rtype]["n"] += 1
            per_type[rtype]["error"] += 1
            per_type[rtype].setdefault("errors", []).append(
                {"id": it.get("id", "?"), "error": str(exc)}
            )
            continue
        bucket = per_type.setdefault(
            rtype, {"n": 0, "correct": 0, "abstain": 0, "error": 0}
        )
        bucket["n"] += 1
        if label.upper() == "ABSTAIN":
            abstain += 1
            bucket["abstain"] += 1
        elif label == gold:
            correct += 1
            bucket["correct"] += 1

    def _rate(a: int, b: int) -> float:
        return round(a / b, 4) if b else 0.0

    return {
        "task": "T232",
        "seed": seed,
        "heldout_capabilities_n": len(heldout),
        "items_total": total,
        "items_scored": scored,
        "items_ambiguous_excluded": len(ambiguous_ids),
        "ambiguous_ids": ambiguous_ids,
        "leaked_ids": leaked,
        "top1_overall": _rate(correct, scored),
        "abstain_overall": _rate(abstain, scored),
        "per_rewrite_type": {
            k: {
                **v,
                "top1": _rate(v.get("correct", 0), v.get("n", 0)),
                "abstain_rate": _rate(v.get("abstain", 0), v.get("n", 0)),
            }
            for k, v in sorted(per_type.items())
        },
        "note": "仅当 router 可加载且留出/推理符号齐全时此结果才可对外；否则应视为 blocked。",
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="T232 L3 同义改写评测")
    ap.add_argument(
        "--router",
        default="experiments/p0_openset_router.py",
        help="openset router 脚本路径",
    )
    ap.add_argument(
        "--rewrites",
        default="experiments/p0_l3_synonym_rewrites.json",
        help="99 条同义改写题面 JSON 路径",
    )
    ap.add_argument(
        "--out",
        default="output/t232_l3_synonym_eval.json",
        help="评测结果输出路径",
    )
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args(argv)

    try:
        report = evaluate(Path(args.router), Path(args.rewrites), seed=args.seed)
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"task": "T232", "status": "BLOCKED", "reason": str(exc)},
                         ensure_ascii=False, indent=2), file=sys.stderr)
        return 2

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
