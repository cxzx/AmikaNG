"""超模训练诊断：按《从零开始写大模型》第 11 章的超参数经验值与过拟合判据给出结论。

书中可用判据（可核对）：
- 11.3.2：d_model 太小抓不到复杂模式、太大易过拟合；论文经验 512/1024。
- 11.4.2：常见头数 8/12/16，单头维度经验 64。
- 11.1.2：学习率"初始较大、随训练逐渐减小"；我们有 warmup + 余弦衰减。
- 1.x/6.x：训练只能学到所给文本关系、不能泛化，就是过拟合 → train 远低于 val。

用法：
  python scripts/diagnose_fit.py                     # 诊断 data/supermodel
  python scripts/diagnose_fit.py --store data/arith_v5 --strict
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_meta(store: Path) -> dict:
    p = store / "meta.json"
    if not p.is_file():
        raise SystemExit(f"没有 meta.json：{p}")
    return json.loads(p.read_text(encoding="utf-8"))


def check_hyper(cfg: dict) -> list[dict]:
    out: list[dict] = []
    d_model = int(cfg.get("d_model") or 0)
    n_heads = int(cfg.get("n_heads") or 1)
    d_ff = int(cfg.get("d_ff") or 0)
    max_seq = int(cfg.get("max_seq") or 0)
    vocab = int(cfg.get("vocab_size") or 0)

    dh = d_model // n_heads if n_heads else 0
    out.append({
        "item": "单头维度 d_model/n_heads",
        "value": dh, "ref": "经验值 64，常见 8/12/16 头配 d_model 512/1024",
        "level": "ok" if dh >= 32 else "warn",
        "note": "" if dh >= 32 else "单头过窄，容易只降 loss 不说话",
    })
    ratio = round(d_ff / d_model, 2) if d_model else 0
    out.append({
        "item": "前馈倍率 d_ff/d_model",
        "value": ratio, "ref": "常见 2~4 倍（原论文 2048/512=4）",
        "level": "ok" if 2 <= ratio <= 4 else "warn",
        "note": "" if 2 <= ratio <= 4 else "倍率偏离 2~4，表达力或算力浪费",
    })
    out.append({
        "item": "上下文 max_seq",
        "value": max_seq, "ref": "至少覆盖一条完整对话；过短会截断答案",
        "level": "ok" if max_seq >= 128 else "warn",
        "note": "" if max_seq >= 128 else "答案容易被截断，评测里会表现为 too_short/截断",
    })
    out.append({
        "item": "词表 vocab_size",
        "value": vocab, "ref": "第 7 章：GPT-3 级词表 100256；中文子词级常见 8k~32k",
        "level": "ok" if vocab >= 4000 else "warn",
        "note": "" if vocab >= 4000 else "字符级小词表，1 个汉字要占多个 token，训练效率低",
    })
    return out


def check_fit(meta: dict) -> dict:
    tr = meta.get("train_loss")
    va = meta.get("val_loss")
    if tr is None or va is None:
        return {"level": "unknown", "note": "meta 里没有 train_loss/val_loss，无法判断"}
    gap = float(va) - float(tr)
    # 判据：val 明显高于 train（gap 大）＝过拟合；两者都高且贴近＝欠拟合。
    if gap > 0.5:
        level, note = "overfit", "val 明显高于 train：优先加语料/正则，而不是加步数"
    elif float(va) > 2.0:
        level, note = "underfit", "train/val 都高且差距小：欠拟合，该加语料、加参数或加步数"
    else:
        level, note = "ok", "train/val 贴近且 val 已较低：可进入评测对比"
    return {"level": level, "train_loss": round(float(tr), 4), "val_loss": round(float(va), 4),
            "gap": round(gap, 4), "note": note}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="data/supermodel")
    ap.add_argument("--strict", action="store_true", help="有 warn 就返回非 0")
    a = ap.parse_args()

    store = ROOT / a.store
    meta = load_meta(store)
    cfg = meta.get("config") or {}
    hyper = check_hyper(cfg)
    fit = check_fit(meta)
    report = {
        "store": str(store.relative_to(ROOT)).replace("\\", "/"),
        "params": meta.get("params"), "steps": meta.get("steps"),
        "pairs": meta.get("pairs"), "train_pairs": meta.get("train_pairs"),
        "val_pairs": meta.get("val_pairs"),
        "hyper": hyper, "fit": fit,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    warns = [h for h in hyper if h["level"] == "warn"]
    if a.strict and (warns or fit["level"] in ("overfit", "underfit")):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())