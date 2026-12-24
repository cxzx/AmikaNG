"""大模型研发插件：把仓库里已有的自研训练/评测/量化/语料/分词能力，做成成员能点的工具。

背景：`amika_ng/selfmodel/` 下本来就有 train.py / corpus.py / tokenizer.py /
weight_quant.py / distill.py / *_eval.py，但那些是给人和 CLI 用的库函数。
成员（聊天模型）只能靠 `[[shell:]]` 手拼命令，参数一错就白跑一轮，而且看不到
结构化结论。这里把常用动作收成固定动词，参数白名单化，输出统一成"数字 + 路径 + 结论"。

刻意不做的事
- 不跑全量训练：本机是 CPU，全量要几小时。`train` 只做小步数验证（默认 10 步，上限 200）。
- 不伪造指标：训练/评测拿不到数就报错，绝不写"预期提升"。
- 不外发数据：语料、权重全在本机，不联网。

命令（`[[mrd:命令 参数]]`）：
  corpus                     语料体检：对话条数、字数、重复率、长短分布
  tok [vocab=760]            分词器检查：词表大小、压缩率（字符/token）
  quant [bits=4]             权重量化对照：FP4 块量化压缩率与相对误差（真算）
  ckpt                       检查点体检：权重/分词器/meta 是否存在、大小、时间
  train [steps=10] [lr=]     小步训练验证：真跑 N 步，返回 loss/ppl 与产出路径
  eval [n=200]               现有权重在验证集上的 loss/ppl（不训练）
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

MAX_TRAIN_STEPS = 200


def _boot(repo: str | Path):
    repo = Path(repo).resolve()
    if str(repo) not in sys.path:
        sys.path.insert(0, str(repo))
    return repo


def _cfg(repo: Path) -> dict:
    """显式给绝对 store_dir：默认值 data/selfmodel 是相对 cwd 的，而调度器跑在
    team/ 目录，直接不传就会把权重找/写到 team/data/selfmodel（砚舟第一次就踩了）。"""
    store = repo / "data" / "selfmodel"
    store.mkdir(parents=True, exist_ok=True)
    return {"selfmodel": {"store_dir": str(store)}}


def _conv(repo: Path) -> Path:
    return repo / "data" / "selfmodel" / "conversations.jsonl"


def _kv(arg: str) -> dict:
    out: dict = {}
    for tok in (arg or "").split():
        if "=" in tok:
            k, v = tok.split("=", 1)
            out[k.strip()] = v.strip()
        elif tok:
            out.setdefault("_", tok)
    return out


def _num(d: dict, key: str, default: float, lo: float, hi: float) -> float:
    try:
        v = float(d.get(key, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


# ---------------- corpus ----------------
def corpus_stats(repo: Path) -> str:
    from amika_ng.selfmodel import corpus as C
    pairs = C.all_dialogues(_conv(repo))
    if not pairs:
        return "### mrd corpus\n[空] 语料文件里没有对话，先 collect_dialogue 收录。"
    qs = [q for q, _ in pairs]
    as_ = [a for _, a in pairs]
    total = sum(len(q) + len(a) for q, a in pairs)
    uniq = len(set(pairs))
    avg_q = sum(len(q) for q in qs) / len(qs)
    avg_a = sum(len(a) for a in as_) / len(as_)
    short = sum(1 for a in as_ if len(a) < 20)
    lines = [
        "### mrd corpus（真实统计）",
        f"- 对话 {len(pairs)} 条 / 去重后 {uniq} 条（重复率 {100 * (1 - uniq / len(pairs)):.1f}%）",
        f"- 总字数 {total:,}，平均问 {avg_q:.0f} 字 / 平均答 {avg_a:.0f} 字",
        f"- 过短回答（<20 字）{short} 条，占 {100 * short / len(pairs):.1f}%",
        f"- 结论：{'可直接用于小步训练' if uniq > 50 else '样本偏少，先补语料再训练'}",
    ]
    return "\n".join(lines)


# ---------------- tokenizer ----------------
def tokenizer_check(repo: Path, arg: str) -> str:
    from amika_ng.selfmodel import corpus as C
    from amika_ng.selfmodel.tokenizer import SelfTokenizer
    kv = _kv(arg)
    vocab = int(_num(kv, "vocab", 760, 128, 4000))
    pairs = C.all_dialogues(_conv(repo))[:1500]
    if not pairs:
        return "### mrd tok\n[空] 没有语料可训练分词器"
    texts = [q for q, _ in pairs] + [a for _, a in pairs]
    t0 = time.time()
    tok = SelfTokenizer()
    tok.train(texts, vocab_size=vocab, min_pair_count=2)
    chars = sum(len(t) for t in texts)
    ids = sum(len(tok.encode(t)) for t in texts[:200])
    chars200 = sum(len(t) for t in texts[:200])
    secs = time.time() - t0
    ratio = chars200 / max(1, ids)
    vocab_total = tok.base_vocab + len(getattr(tok, "merges", []) or [])
    return "\n".join([
        "### mrd tok（真训练词表）",
        f"- 词表 {vocab_total} 个 token（基础 {tok.base_vocab} + 合并 {vocab_total - tok.base_vocab}），"
        f"语料 {len(texts)} 段 / {chars:,} 字，耗时 {secs:.1f}s",
        f"- 压缩率：{ratio:.2f} 字符/token（前 200 段实测 {ids} token）",
        f"- 结论：{'压缩率偏低，可加大 vocab 或换 BPE 变体' if ratio < 1.5 else '压缩率正常'}",
    ])


# ---------------- quant ----------------
def quant_check(repo: Path, arg: str) -> str:
    import numpy as np
    from amika_ng.selfmodel import train as T
    from amika_ng.selfmodel import weight_quant as Q
    kv = _kv(arg)
    bits = int(_num(kv, "bits", 4, 4, 4))   # 目前只有 FP4(E2M1) 实现
    paths = T.model_paths(_cfg(repo))
    model_file = Path(paths["model"])
    src = "真实权重"
    w = None
    if model_file.exists():
        try:
            npz = np.load(model_file, allow_pickle=True)
            arrays = [npz[k] for k in npz.files if getattr(npz[k], "size", 0) > 4096]
            if arrays:
                w = max(arrays, key=lambda a: a.size).astype(np.float64)
        except Exception:  # noqa: BLE001
            w = None
    if w is None:
        src = "仓库暂无可用权重，用同规模随机张量做机制验证"
        rng = np.random.default_rng(20261224)
        w = rng.normal(0, 0.02, size=64 * 768).astype(np.float64)
    packed, scales, n = Q.quantize_fp4_blockwise(w)
    deq = Q.dequantize_fp4_blockwise(packed, scales, n).reshape(w.shape)
    err = float(np.linalg.norm(deq - w) / max(1e-12, np.linalg.norm(w)))
    fp32_bytes = w.size * 4
    q_bytes = packed.nbytes + scales.nbytes
    return "\n".join([
        "### mrd quant（真量化，不是估算）",
        f"- 来源：{src}；张量 {w.size:,} 元素（{w.shape}）",
        f"- 压缩：{fp32_bytes / 1024:.1f} KB → {q_bytes / 1024:.1f} KB，{fp32_bytes / q_bytes:.1f}×（FP{bits} 块量化，块 32）",
        f"- 相对误差 L2：{err * 100:.2f}%",
        f"- 结论：{'误差可接受，可进导出流程' if err < 0.1 else '误差偏大，检查块大小或是否该保留全精度'}",
    ])


# ---------------- ckpt ----------------
def ckpt_info(repo: Path) -> str:
    from amika_ng.selfmodel import train as T
    paths = T.model_paths(_cfg(repo))
    lines = [f"### mrd ckpt\n- 目录：{paths['dir']}"]
    for name in ("model", "tokenizer", "meta", "conversations"):
        p = Path(paths[name])
        if p.exists():
            st = p.stat()
            lines.append(f"- {name}: 有 {st.st_size / 1024:.1f} KB，改动 {time.strftime('%Y-%m-%d %H:%M', time.localtime(st.st_mtime))}")
        else:
            lines.append(f"- {name}: 缺")
    meta = Path(paths["meta"])
    if meta.exists():
        try:
            d = json.loads(meta.read_text(encoding="utf-8"))
            keep = {k: d[k] for k in list(d)[:8]}
            lines.append("- meta 摘要：" + json.dumps(keep, ensure_ascii=False)[:400])
        except Exception:  # noqa: BLE001
            lines.append("- meta 摘要：读取失败（文件可能损坏）")
    return "\n".join(lines)


# ---------------- train / eval ----------------
def train_run(repo: Path, arg: str) -> str:
    from amika_ng.selfmodel import train as T
    kv = _kv(arg)
    steps = int(_num(kv, "steps", 10, 1, MAX_TRAIN_STEPS))
    lr = kv.get("lr")
    t0 = time.time()
    logs: list[str] = []
    rec = T.train_from_config(_cfg(repo), steps=steps,
                              lr=float(lr) if lr else None,
                              verbose=False, log_fn=logs.append)
    secs = time.time() - t0
    shown = {k: rec[k] for k in ("steps", "loss", "eval_loss", "ppl", "params", "path")
             if k in rec}
    tail = "\n".join(logs[-6:])
    return "\n".join([
        "### mrd train（真跑）",
        f"- 步数 {steps}，耗时 {secs:.1f}s",
        "- 返回：" + json.dumps(shown, ensure_ascii=False)[:600],
        f"- 日志尾：{tail[:500]}",
        f"- 结论：{'小步训练通路正常' if rec else '训练没返回记录，检查 selfmodel 目录与语料'}",
    ])


def eval_run(repo: Path, arg: str) -> str:
    from amika_ng.selfmodel import corpus as C
    from amika_ng.selfmodel import train as T
    kv = _kv(arg)
    n = int(_num(kv, "n", 200, 10, 2000))
    pairs = C.all_dialogues(_conv(repo))
    if len(pairs) < 10:
        return "### mrd eval\n[空] 语料不足 10 条，无法评测"
    val = pairs[-min(n, len(pairs)):]
    model, tok = T.load_model(_cfg(repo))
    sc = 128
    try:
        loss = T.evaluate(model, tok, val, sc)
    except Exception as exc:  # noqa: BLE001
        return f"### mrd eval\n[失败] {type(exc).__name__}: {exc}"
    import math
    return "\n".join([
        "### mrd eval（真跑验证集）",
        f"- 样本 {len(val)} 条，max_seq {sc}",
        f"- loss {loss:.4f}，ppl {math.exp(min(20, loss)):.2f}",
        f"- 结论：{'优于随机（ppl<词表规模）' if loss < 8 else '接近随机，需继续训练'}",
    ])


def run(cmd: str, arg: str, repo: str | Path) -> str:
    repo = _boot(repo)
    cmd = (cmd or "").strip().lower()
    fn = {"corpus": lambda: corpus_stats(repo),
          "tok": lambda: tokenizer_check(repo, arg),
          "quant": lambda: quant_check(repo, arg),
          "ckpt": lambda: ckpt_info(repo),
          "train": lambda: train_run(repo, arg),
          "eval": lambda: eval_run(repo, arg)}.get(cmd)
    if fn is None:
        return (f"### mrd\n[未知命令] {cmd}；可用：corpus / tok / quant / ckpt / train / eval")
    try:
        return fn()
    except Exception as exc:  # noqa: BLE001
        return f"### mrd {cmd}\n[失败] {type(exc).__name__}: {exc}"
