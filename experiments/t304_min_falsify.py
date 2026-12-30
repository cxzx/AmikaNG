# -*- coding: utf-8 -*-
"""T304 可行性最小实验：证伪「混合检索 sum 融合优于 max 融合」假设。

clean-room 实现，纯标准库。合成受控数据 + 固定种子，配对双臂：
  A 臂：score_sum = kw + vec
  B 臂：score_max = max(kw, vec)
指标：recall@10（每查询前 10 名中真相关文档的占比），配对比较。
显著性：Welch t 检验（标准库实现），alpha=0.05，双尾。

用法：
  python experiments/t304_min_falsify.py            # 跑实验，打印结论
  python experiments/t304_min_falsify.py --json out # 额外写结果 JSON
"""
import argparse
import json
import math
import random
import sys

SEED = 20261230
N_QUERIES = 200          # 每查询集样本量（协议固定，不许改）
N_DOCS = 50              # 每查询候选文档数
N_REL = 8                # 每查询真相关文档数
TOPK = 10
ALPHA = 0.05
KW_NOISE = 1.0           # 关键词分数噪声 std
VEC_NOISE = 1.0          # 向量分数噪声 std
SIGNAL = 0.8             # 相关文档相对无关文档的真实信号增量


def gen_query(rng):
    """生成一个查询的候选分数：前 N_REL 个为真相关文档。"""
    docs = []
    for i in range(N_DOCS):
        rel = i < N_REL
        base = SIGNAL if rel else 0.0
        kw = max(0.0, base + rng.gauss(0, KW_NOISE))
        vec = max(0.0, base + rng.gauss(0, VEC_NOISE))
        docs.append((rel, kw, vec))
    return docs


def recall_at_k(docs, score_fn, k=TOPK):
    ranked = sorted(docs, key=lambda d: score_fn(d), reverse=True)
    hits = sum(1 for d in ranked[:k] if d[0])
    return hits / min(N_REL, k)


def welch_t(xs, ys):
    """Welch t 统计量与近似自由度（配对差异的均值检验）。"""
    n = len(xs)
    ds = [x - y for x, y in zip(xs, ys)]
    m = sum(ds) / n
    var = sum((d - m) ** 2 for d in ds) / (n - 1)
    if var == 0:
        return (0.0, float("inf"), m)
    t = m / math.sqrt(var / n)
    df = (var / n) ** 2 / ((var / n) ** 2 / (n - 1))  # 配对=单样本 t
    return (t, df, m)


def p_two_tailed(t, df):
    """正态近似双尾 p 值（df 较大时误差可忽略；实验报告注明此近似）。"""
    if df <= 0:
        return 1.0
    z = abs(t)
    return 2.0 * (1.0 - 0.5 * (1.0 + math.erf(z / math.sqrt(2.0))))


def run(seed=SEED, n=N_QUERIES):
    rng = random.Random(seed)
    a, b = [], []
    for _ in range(n):
        docs = gen_query(rng)
        a.append(recall_at_k(docs, lambda d: d[1] + d[2]))
        b.append(recall_at_k(docs, lambda d: max(d[1], d[2])))
    t, df, mean_diff = welch_t(a, b)
    p = p_two_tailed(t, df)
    sig = p < ALPHA
    verdict = ("支持（sum 显著优于 max）" if mean_diff > 0 and sig else
               "否证（sum 未显著优于 max；若 mean_diff<=0 则直接否证）"
               if not sig else "反向显著（max 优于 sum），假设被否证")
    return {"seed": seed, "n_queries": n, "n_docs": N_DOCS,
            "mean_recall_sum": sum(a) / n, "mean_recall_max": sum(b) / n,
            "mean_diff": mean_diff, "t": t, "df": df, "p": p,
            "alpha": ALPHA, "significant": sig, "verdict": verdict,
            "note": "p 值用正态近似（math.erf），df 大时误差可忽略"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", default=None, help="结果 JSON 落盘路径")
    ap.add_argument("--seed", type=int, default=SEED)
    ap.add_argument("--n", type=int, default=N_QUERIES)
    args = ap.parse_args()
    r = run(args.seed, args.n)
    lines = [
        "T304 最小实验结果（合成数据，固定种子 %d，n=%d 查询）" % (r["seed"], r["n_queries"]),
        "recall@10  sum 融合: %.4f" % r["mean_recall_sum"],
        "recall@10  max 融合: %.4f" % r["mean_recall_max"],
        "配对均值差(sum-max): %.4f  t=%.3f  df=%.0f  p=%.4g (alpha=%.2f)" % (
            r["mean_diff"], r["t"], r["df"], r["p"], r["alpha"]),
        "结论: %s" % r["verdict"],
        "注: %s" % r["note"],
    ]
    print("\n".join(lines))
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(r, f, ensure_ascii=False, indent=2)
        print("结果已写入: %s" % args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
