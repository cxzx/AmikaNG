# -*- coding: utf-8 -*-
"""name-that-llm 最小可复现基线（T337）。

口径（团队事实库 2027-01-02）：
- seed = 340
- 分层切分：训练 70% / 验证 15% / 冻结测试 15%
- 主指标：accuracy；辅助：混淆矩阵
- 记录：数据 SHA-256、切分哈希、运行时间

待核实（脚本不编造，缺输入即退出）：
- voicegender 数据集本地路径与列名（--data 指定，默认路径未在资料中出现）
- 竞赛官方评测指标（未拿到规则原文，本脚本以 accuracy 为内部口径）

用法：
    python experiments/name_that_llm_baseline.py --data <voicegender.csv> \
        [--label label] [--out artifacts/name_that_llm_baseline.json]

只依赖 numpy/scikit-learn/pandas（requirements-dev 范围内，未逐项核实版本）。
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
import time
from pathlib import Path

SEED = 340
SPLIT = (0.70, 0.15, 0.15)  # train / val / frozen test


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser(description="name-that-llm minimal baseline")
    ap.add_argument("--data", required=True, help="voicegender CSV 路径（待核实默认路径）")
    ap.add_argument("--label", default="label", help="标签列名（待核实，默认 'label'）")
    ap.add_argument("--out", default="artifacts/name_that_llm_baseline.json")
    args = ap.parse_args()

    data_path = Path(args.data)
    if not data_path.exists():
        print(f"[BLOCKED] 数据文件不存在: {data_path}（voicegender 本地路径待核实）", file=sys.stderr)
        return 2

    import pandas as pd
    from sklearn.ensemble import RandomForestClassifier
    from sklearn.metrics import accuracy_score, confusion_matrix
    from sklearn.model_selection import train_test_split

    t0 = time.time()
    df = pd.read_csv(data_path)
    if args.label not in df.columns:
        print(
            f"[BLOCKED] 标签列 '{args.label}' 不在数据列中；实际列: {list(df.columns)}（列名待核实）",
            file=sys.stderr,
        )
        return 2

    y = df[args.label]
    X = df.drop(columns=[args.label])
    # 非数值列一律丢弃，保证最小基线可跑；特征工程留待后续迭代
    X = X.select_dtypes(include=["number"])
    dropped = sorted(set(df.columns) - set(X.columns) - {args.label})

    # 冻结切分：train 70 / val 15 / frozen test 15，两次分层切分，seed 固定
    X_tr, X_tmp, y_tr, y_tmp = train_test_split(
        X, y, test_size=1 - SPLIT[0], random_state=SEED, stratify=y
    )
    rel = SPLIT[2] / (SPLIT[1] + SPLIT[2])
    X_val, X_te, y_val, y_te = train_test_split(
        X_tmp, y_tmp, test_size=rel, random_state=SEED, stratify=y_tmp
    )

    clf = RandomForestClassifier(n_estimators=300, random_state=SEED, n_jobs=-1)
    clf.fit(X_tr, y_tr)

    def evaluate(Xs, ys):
        pred = clf.predict(Xs)
        return {
            "accuracy": round(float(accuracy_score(ys, pred)), 6),
            "confusion_matrix": confusion_matrix(ys, pred).tolist(),
            "labels": sorted(map(str, set(ys))),
        }

    val_res = evaluate(X_val, y_val)
    test_res = evaluate(X_te, y_te)  # 冻结测试集：只评一次，不回调

    split_hash = hashlib.sha256(
        json.dumps(
            {
                "train_idx": list(X_tr.index),
                "val_idx": list(X_val.index),
                "test_idx": list(X_te.index),
            }
        ).encode()
    ).hexdigest()

    report = {
        "baseline_name": "voicegender-rf-minimal-v1",
        "seed": SEED,
        "split": {"train": SPLIT[0], "val": SPLIT[1], "frozen_test": SPLIT[2]},
        "data": {
            "path": str(data_path),
            "sha256": sha256_file(data_path),
            "rows": int(len(df)),
            "label_column": args.label,
            "numeric_features": int(X.shape[1]),
            "dropped_non_numeric_columns": dropped,
        },
        "split_index_sha256": split_hash,
        "val": val_res,
        "frozen_test": test_res,
        "runtime_seconds": round(time.time() - t0, 3),
        "env": {"python": platform.python_version(), "platform": platform.platform()},
        "todo_unverified": [
            "voicegender 官方列名与评测指标未核实（未拿到竞赛规则原文）",
            "数据 SHA-256 首次记录于本报告，需问渠侧封存索引复核",
        ],
    }

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
