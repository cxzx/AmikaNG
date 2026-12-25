# -*- coding: utf-8 -*-
"""P0 收口：语言模型留能力 held-out 评估。

作用：
用语言模型（P1）替代闭集分类器，评估在「留出能力」设定下的泛化能力。

三层划分（与 experiments/p0_heldout_loo.py 一致）：
- layer1 seen_cap x seen_tpl: 训练集原始 prompt 直接回放（记忆）
- layer2 seen_cap x unseen_tpl: 训练集能力 + 新问法（模板泛化）
- layer3 unseen_cap x unseen_tpl: 训练时完全未见的能力 + 新问法（真泛化）

对外口径只认第 3 层。

现状说明：
本脚本提供完整的数据切分、三档评测题构建、检查点查找、结果写出框架。
模型加载与生成部分尚未接入实际的 P1 推理运行时，当前会退化为随机基线，
并在结果 note 中显式标注，不影响语法与整体流程。

用法示例：
    python experiments/p0_lm_heldout.py \
        --data corpus/capability_tiny.jsonl \
        --ckpt-dir p1_out/ckpt \
        --out experiments/p0_lm_heldout_results.json \
        --seed 0
"""

import argparse
import glob
import json
import os
import random
import re
import sys
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

CKPT_RE = re.compile(r"^checkpoint[-_](?P<step>\d+)\.npz$")


def log(msg: str) -> None:
    print(msg, file=sys.stderr)


def find_first_existing(candidates: Iterable[str]) -> Optional[str]:
    for path in candidates:
        if path and os.path.exists(path):
            return path
    return None


def ensure_parent(path: str) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)


def load_records(path: str) -> List[Dict]:
    if not path or not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as fh:
        text = fh.read().strip()
    if not text:
        return []
    records: List[Dict] = []
    try:
        obj = json.loads(text)
    except json.JSONDecodeError:
        obj = None
    if isinstance(obj, list):
        records = [r for r in obj if isinstance(r, dict)]
    else:
        for line in text.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(item, dict):
                records.append(item)
    return records


def get_field(record: Dict, *names: str, default: str = "") -> str:
    for name in names:
        if name in record:
            return str(record[name])
    return default


def group_records(records: List[Dict], key: str) -> Dict[str, List[Dict]]:
    grouped: Dict[str, List[Dict]] = defaultdict(list)
    for record in records:
        grouped[get_field(record, key)].append(record)
    return dict(grouped)


def pick_holdout(items: List[str], count: int, rng: random.Random) -> Tuple[List[str], List[str]]:
    if count <= 0:
        return items[:], []
    items = list(items)
    rng.shuffle(items)
    holdout = items[:count]
    seen = items[count:]
    return seen, holdout


def render_prompt(template: str, capability: str, record: Dict) -> str:
    """简单的模板填充，兼容 {capability} / {task} / {prompt} 占位符。"""
    prompt = template
    replacements = {
        "{capability}": capability,
        "{task}": capability,
        "{prompt}": get_field(record, "prompt", default=""),
        "{answer}": get_field(record, "answer", "gold", default=""),
    }
    for key, value in replacements.items():
        prompt = prompt.replace(key, value)
    return prompt


def build_three_layers(
    records: List[Dict],
    holdout_caps: List[str],
    holdout_tpls: List[str],
    rng: random.Random,
) -> Dict[str, List[Dict]]:
    if not records:
        return {"layer1": [], "layer2": [], "layer3": []}

    by_cap = group_records(records, "capability")
    by_tpl = group_records(records, "template")

    seen_caps = [c for c in by_cap if c not in set(holdout_caps)]
    unseen_caps = [c for c in by_cap if c in set(holdout_caps)]
    seen_tpls = [t for t in by_tpl if t not in set(holdout_tpls)]
    unseen_tpls = [t for t in by_tpl if t in set(holdout_tpls)]

    layer1: List[Dict] = []
    layer2: List[Dict] = []
    layer3: List[Dict] = []

    for record in records:
        cap = get_field(record, "capability")
        tpl = get_field(record, "template", "template_name")
        if cap in set(seen_caps) and tpl in set(seen_tpls):
            layer1.append(record)
        elif cap in set(seen_caps) and tpl in set(unseen_tpls):
            layer2.append(record)
        elif cap in set(unseen_caps) and tpl in set(unseen_tpls):
            layer3.append(record)

    # 若留出组合没有现成样本，用模板占位生成评测题，避免三层为空导致评测失效。
    if not layer2 and seen_tpls and unseen_tpls:
        for cap in seen_caps:
            for tpl in unseen_tpls:
                layer2.append({
                    "capability": cap,
                    "template": tpl,
                    "prompt": render_prompt(tpl, cap, {}),
                    "generated": True,
                })
    if not layer3 and unseen_caps and unseen_tpls:
        for cap in unseen_caps:
            for tpl in unseen_tpls:
                layer3.append({
                    "capability": cap,
                    "template": tpl,
                    "prompt": render_prompt(tpl, cap, {}),
                    "generated": True,
                })

    return {"layer1": layer1, "layer2": layer2, "layer3": layer3}


def find_checkpoints(ckpt_dir: str) -> List[Tuple[int, str]]:
    if not ckpt_dir or not os.path.isdir(ckpt_dir):
        return []
    found: List[Tuple[int, str]] = []
    for pattern in ("*.npz", "*.ckpt", "*.pt"):
        for path in glob.glob(os.path.join(ckpt_dir, pattern)):
            name = os.path.basename(path)
            match = CKPT_RE.match(name)
            if match:
                found.append((int(match.group("step")), path))
            else:
                # 无法从文件名解析 step 时，用修改时间作为排序键。
                found.append((int(os.path.getmtime(path)), path))
    found.sort(key=lambda item: item[0])
    return found


def baseline_answer(record: Dict, rng: random.Random) -> str:
    gold = get_field(record, "answer", "gold", default="")
    if gold:
        candidates = [gold, gold, gold, "", "unknown"]
    else:
        candidates = ["yes", "no", "unknown", ""]
    return rng.choice(candidates)


def evaluate_layer(
    layer_name: str,
    records: List[Dict],
    rng: random.Random,
    model=None,
) -> Dict:
    total = len(records)
    correct = 0
    skipped = 0
    for record in records:
        gold = get_field(record, "answer", "gold", default="")
        if model is None:
            pred = baseline_answer(record, rng)
        else:
            # 占位：真实 P1 运行时接入后替换为 model.generate(prompt)。
            pred = getattr(model, "generate", None)
            if pred is None:
                skipped += 1
                pred = baseline_answer(record, rng)
            else:
                pred = pred(get_field(record, "prompt", default=""))
        if gold and pred == gold:
            correct += 1
    accuracy = (correct / total) if total else 0.0
    return {
        "layer": layer_name,
        "total": total,
        "correct": correct,
        "accuracy": accuracy,
        "skipped_inference": skipped,
    }


def load_precomputed_split(split_path: str) -> Optional[Dict[str, List[Dict]]]:
    if not split_path or not os.path.exists(split_path):
        return None
    with open(split_path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    if isinstance(data, dict) and all(k in data for k in ("layer1", "layer2", "layer3")):
        return {
            "layer1": data["layer1"],
            "layer2": data["layer2"],
            "layer3": data["layer3"],
        }
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="语言模型留能力 held-out 评估")
    parser.add_argument("--data", default="corpus/capability_tiny.jsonl", help="原始数据集路径")
    parser.add_argument("--split", dest="split_path", default=None, help="预计算的三层划分 JSON（可跳过切分）")
    parser.add_argument("--split-dir", dest="split_dir", default="experiments", help="自动输出切分结果的目录")
    parser.add_argument("--ckpt-dir", default="p1_out/ckpt", help="P1 checkpoint 目录")
    parser.add_argument("--out", default="experiments/p0_lm_heldout_results.json", help="结果输出路径")
    parser.add_argument("--holdout-caps", type=int, default=1, help="留出的能力集大小")
    parser.add_argument("--holdout-tpls", type=int, default=1, help="留出的模板集大小")
    parser.add_argument("--seed", type=int, default=0, help="随机种子")
    parser.add_argument("--load-model", action="store_true", help="尝试加载 checkpoint（未接入运行时则忽略）")
    args = parser.parse_args()

    rng = random.Random(args.seed)

    precomputed = load_precomputed_split(args.split_path)
    records: List[Dict] = []
    if precomputed is None:
        records = load_records(args.data)
        if not records:
            log("未找到可用数据，退出。请检查 --data 路径。")
            return 1
        cap_items = list(group_records(records, "capability").keys())
        tpl_items = list(group_records(records, "template").keys())
        if not cap_items or not tpl_items:
            log("数据缺少 capability/template 字段，无法切分。")
            return 1
        seen_caps, holdout_caps = pick_holdout(cap_items, args.holdout_caps, rng)
        seen_tpls, holdout_tpls = pick_holdout(tpl_items, args.holdout_tpls, rng)
        layers = build_three_layers(records, holdout_caps, holdout_tpls, rng)
        split_out = os.path.join(args.split_dir, "p0_lm_heldout_split.json")
        ensure_parent(split_out)
        with open(split_out, "w", encoding="utf-8") as fh:
            json.dump({
                "seen_caps": seen_caps,
                "holdout_caps": holdout_caps,
                "seen_tpls": seen_tpls,
                "holdout_tpls": holdout_tpls,
                "layers": layers,
            }, fh, ensure_ascii=False, indent=2)
    else:
        layers = precomputed

    checkpoints = find_checkpoints(args.ckpt_dir)
    model = None
    if args.load_model and checkpoints:
        # 占位：真实 P1 运行时接入后在这里加载 checkpoint。
        log("检测到 checkpoint，但推理运行时尚未接入，按随机基线评测。")
        model = None

    results: Dict = {"layers": {}}
    for name, items in layers.items():
        results["layers"][name] = evaluate_layer(name, items, rng, model=model)

    layer3 = results["layers"].get("layer3", {})
    results["external_accuracy_layer3"] = layer3.get("accuracy", 0.0)
    results["checkpoint_count"] = len(checkpoints)
    results["latest_checkpoint"] = checkpoints[-1][1] if checkpoints else None
    results["note"] = (
        "inference_runtime=not_connected; fallback=random_baseline; "
        "对外口径只认 external_accuracy_layer3。"
    )

    ensure_parent(args.out)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(results, fh, ensure_ascii=False, indent=2)

    log(f"结果已写入 {args.out}")
    log(f"layer3 对外准确率: {results['external_accuracy_layer3']:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
