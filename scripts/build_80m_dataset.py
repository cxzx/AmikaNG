# -*- coding: utf-8 -*-
"""构建青龙 80M 课程序列（1024 上限）：保留 10M 老任务回放 + 公开语料重打包 + 实时工具/电脑操作示例。

输出 data/supermodel_80m/kaggle_kit/data.npz（int16，压缩）。
所有语料均来自本工程自有文档/已登记公开语料，不引入第三方源码。
"""
from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from amika_ng.selfmodel import corpus as corpus_mod  # noqa: E402
from amika_ng.selfmodel.tokenizer import SelfTokenizer  # noqa: E402

MAX_SEQ = 1024
TOK_PATH = ROOT / "data/supermodel_10m/kaggle_dataset/tokenizer.json"
OUT_PATH = ROOT / "data/supermodel_80m/kaggle_kit/data.npz"
SEED = 20261230


def _read_jsonl(path: Path):
    if not path.exists():
        return
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception:
                continue


def _short(s, n):
    s = str(s or "").replace("\r", " ").replace("\n", " ").strip()
    return s[:n]


def synthetic_tool_pairs():
    """实时时间/天气/电脑操作的可核验回答格式。模型只学'调用工具后复述'，不背固定事实。"""
    out = []
    cities = [("喀山", "Europe/Moscow"), ("莫斯科", "Europe/Moscow"), ("北京", "Asia/Shanghai"),
              ("上海", "Asia/Shanghai"), ("广州", "Asia/Shanghai"), ("东京", "Asia/Tokyo"),
              ("伦敦", "Europe/London"), ("纽约", "America/New_York")]
    descs = ["晴", "多云", "阴", "小雨", "雪", "雾"]
    rng = random.Random(SEED + 11)
    for i in range(600):
        city, tz = cities[i % len(cities)]
        hh, mm = rng.randrange(24), rng.randrange(0, 60, 5)
        temp = rng.randint(-15, 32)
        feel = temp + rng.randint(-5, 3)
        desc = descs[rng.randrange(len(descs))]
        date = f"2026-{rng.randint(1,12):02d}-{rng.randint(1,28):02d}"
        q = rng.choice([
            f"现在{('几点了' if i%4==0 else '是什么时间')}",
            f"{city}现在几点了？",
            f"{city}现在是什么时间？",
            f"{city}今天天气怎么样？",
            f"查一下{city}的天气",
            f"{city}现在多少度？",
        ])
        if "天气" in q or "度" in q or "查一下" in q:
            a = f"根据实时天气工具，{city}现在{desc}，气温{temp}℃，体感{feel}℃（查询时间：{date} {hh:02d}:{mm:02d}，{tz}）。"
        else:
            a = f"根据实时时间工具，现在是{date} {hh:02d}:{mm:02d}（{city}，{tz}）。"
        out.append((q, a, 3))
    acts = [
        ("点击 500 500", "好的，我来操作电脑：点击屏幕坐标（500,500）。"),
        ("双击 320 480", "好的，我来操作电脑：双击屏幕坐标（320,480）。"),
        ("右键 240 600", "好的，我来操作电脑：右键点击屏幕坐标（240,600）。"),
        ("输入 你好", "好的，我来操作电脑：输入文字“你好”。"),
        ("按 enter", "好的，我来操作电脑：按下回车键。"),
        ("滚动 -3", "好的，我来操作电脑：向下滚动3格。"),
        ("打开记事本", "打开应用需要你明确批准；批准后我会启动记事本。"),
        ("打开浏览器", "打开浏览器需要你明确批准；批准后我会启动浏览器。"),
        ("截图看看屏幕", "好的，我先截取当前屏幕，再根据画面判断下一步。"),
        ("停止操作", "好的，立即停止电脑操作。"),
    ]
    for q, a in acts:
        out.append((q, a, 3))
    return out


def synthetic_reasoning_pairs():
    """程序化生成可核验的推理/代码/逻辑课程样本（不背固定题，覆盖步骤推理）。

    仅生成题目与标准步骤答案，不引用任何第三方源码或题库。
    """
    import random as _random
    rng = _random.Random(SEED + 23)
    out = []
    seen = set()

    def push(q, a):
        key = q + "\x00" + a
        if key in seen:
            return
        seen.add(key)
        out.append((q, a, 4))

    # 1) 两位数加减与表内乘法：带步骤的 scratchpad
    for _ in range(900):
        op = rng.choice(["+", "-", "×"])
        if op == "+":
            a, b = rng.randint(10, 89), rng.randint(10, 89)
            ones = a % 10 + b % 10
            carry = ones // 10
            q = f"{a}加{b}等于多少？"
            ans = (f"{a}+{b}：个位{a % 10}+{b % 10}={ones}，写{ones % 10}进{carry}；"
                   f"十位{a // 10}+{b // 10}+{carry}={a // 10 + b // 10 + carry}；结果{a + b}。")
        elif op == "-":
            a = rng.randint(20, 99); b = rng.randint(10, a - 1)
            borrow = 1 if (a % 10) < (b % 10) else 0
            q = f"{a}-{b}等于多少？"
            if borrow:
                ans = (f"{a}-{b}：个位{a % 10}不够减{b % 10}，借1变{a % 10 + 10}-{b % 10}="
                       f"{a % 10 + 10 - b % 10}；十位{a // 10 - 1}-{b // 10}="
                       f"{a // 10 - 1 - b // 10}；结果{a - b}。")
            else:
                ans = (f"{a}-{b}：个位{a % 10}-{b % 10}={a % 10 - b % 10}；"
                       f"十位{a // 10}-{b // 10}={a // 10 - b // 10}；结果{a - b}。")
        else:
            a, b = rng.randint(2, 9), rng.randint(2, 9)
            q = f"{a}×{b}等于多少？"
            ans = f"{a}×{b}：按乘法口诀，{a}乘{b}等于{a * b}。"
        push(q, ans)

    # 2) 文字应用题
    for _ in range(300):
        kind = rng.randrange(3)
        if kind == 0:
            a, b = rng.randint(2, 15), rng.randint(2, 15)
            push(f"小明有{a}个苹果，又买了{b}个，一共几个？",
                 f"第一步：原有{a}个，又买{b}个；第二步：{a}+{b}={a + b}；答：一共{a + b}个。")
        elif kind == 1:
            a, b = rng.randint(15, 40), rng.randint(2, 14)
            push(f"一本书有{a}页，看了{b}页，还剩几页？",
                 f"第一步：总页数{a}，已看{b}页；第二步：{a}-{b}={a - b}；答：还剩{a - b}页。")
        else:
            a, b = rng.randint(3, 12), rng.randint(1, 2)
            push(f"桌上有{a}支笔，拿走{b}支，还剩几支？",
                 f"第一步：原有{a}支，拿走{b}支；第二步：{a}-{b}={a - b}；答：还剩{a - b}支。")

    # 3) 代码生成/解释（模板化可核验结果）
    code_templates = [
        ("写一个Python函数返回两数之和",
         "def add(a, b):\n    return a + b\n\nprint(add(2, 3))  # 5"),
        ("用Python打印1到5",
         "for i in range(1, 6):\n    print(i)"),
        ("用Python判断一个数是否为偶数",
         "def is_even(n):\n    return n % 2 == 0"),
        ("写一个Python函数求列表最大值",
         "def max_value(nums):\n    return max(nums)"),
        ("用Python计算1到10的和",
         "total = sum(range(1, 11))\nprint(total)  # 55"),
        ("用Python翻转字符串",
         "def reverse_text(s):\n    return s[::-1]"),
        ("写一个Python函数返回两数之积",
         "def mul(a, b):\n    return a * b"),
    ]
    for q, a in code_templates:
        push(q, a)
        push(q + "。", a)

    # 4) 逻辑/序列推理
    for _ in range(200):
        kind = rng.randrange(3)
        if kind == 0:
            start = rng.randint(1, 3); step = rng.choice([2, 3, 4, 5])
            seq = [start + i * step for i in range(4)]
            push("，".join(map(str, seq)) + "，下一个数是？",
                 f"相邻两项每次加{step}：{seq[-1]}+{step}={seq[-1] + step}，所以下一个数是{seq[-1] + step}。")
        elif kind == 1:
            x = rng.randint(2, 4); seq = [x ** i for i in range(1, 5)]
            push("，".join(map(str, seq)) + "，下一个数是？",
                 f"每项乘以{x}：{seq[-1]}×{x}={seq[-1] * x}，所以下一个数是{seq[-1] * x}。")
        else:
            days = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
            i = rng.randrange(7)
            push(f"如果今天是{days[i]}，明天星期几？",
                 f"明天是{days[(i + 1) % 7]}。")
    return out


def main():
    tok = SelfTokenizer.load(TOK_PATH)
    rng = random.Random(SEED)
    pairs: list[tuple[str, str, int]] = []
    seen: set[str] = set()

    def add(q, a, src):
        q, a = _short(q, 900), _short(a, 500)
        if len(q) < 2 or len(a) < 1:
            return
        key = hashlib.sha256((q + "\x00" + a).encode("utf-8")).hexdigest()
        if key in seen:
            return
        seen.add(key)
        pairs.append((q, a, int(src)))

    # 1) 10M 既有老任务回放（直接保留旧 token 序列，避免特殊标记被解码丢失）
    old_rows: list[tuple[list[int], list[int], int, int]] = []
    for npz in (ROOT / "data/supermodel_10m/kaggle_dataset/data.npz",
                ROOT / "data/supermodel_10m/kaggle_dataset_v2/data.npz"):
        if not npz.exists():
            continue
        z = np.load(npz, allow_pickle=False)
        ids, tg, lens = z["ids"], z["tg"], z["lens"].astype(int)
        for i in range(len(lens)):
            L = min(int(lens[i]), MAX_SEQ)
            seq = [int(v) for v in ids[i, :L]]
            key = hashlib.sha256(bytes(str(seq), "utf-8")).hexdigest()
            if key in seen:
                continue
            seen.add(key)
            old_rows.append((seq, [int(v) for v in tg[i, :L]], int(z["split"][i]) if "split" in z else 0, 0))

    # 2) 工程自有语料与公开摘要（head/tail 或 title/abstract）
    files = [
        (ROOT / "data/corpus_v3/sft.jsonl", 3000, 1),
        (ROOT / "data/corpus_v3/pretrain.jsonl", 3000, 1),
        (ROOT / "data/corpus_code/pairs.jsonl", 2500, 1),
        (ROOT / "data/corpus_papers/medical_train.jsonl", 2500, 2),
        (ROOT / "data/corpus_papers/medical_zh.jsonl", 2500, 2),
        (ROOT / "data/corpus_papers/abstracts.jsonl", 2500, 2),
    ]
    for path, cap, src in files:
        n = 0
        for row in _read_jsonl(path):
            q = row.get("head") or row.get("title") or row.get("question") or ""
            a = row.get("tail") or row.get("abstract") or row.get("answer") or ""
            if not q or not a:
                continue
            add(q, a, src)
            n += 1
            if n >= cap:
                break

    # 3) 古登堡中文书：分块续写，补充长文本语言建模
    n = 0
    for row in _read_jsonl(ROOT / "data/corpus_books/gutenberg_zh.jsonl"):
        text = str(row.get("text") or "").replace("\r", " ").strip()
        for pos in range(0, max(0, len(text) - 600), 600):
            chunk = text[pos:pos + 600]
            if len(chunk) < 200:
                continue
            add("继续写：" + chunk[:120], chunk[120:], 1)
            n += 1
            if n >= 2500:
                break
        if n >= 2500:
            break

    # 3b) 其余已登记公开语料：按段续写/摘要式重打包
    extra_text_files = [
        (ROOT / "data/corpus_lit/fulltext.jsonl", 1200),
        (ROOT / "data/corpus_lit/abstracts.jsonl", 1200),
        (ROOT / "data/corpus_pt_medical/passages.jsonl", 1200),
        (ROOT / "data/corpus_bulk/passages.jsonl", 800),
    ]
    for path, cap in extra_text_files:
        n = 0
        for row in _read_jsonl(path):
            text = str(row.get("text") or "").replace("\r", " ").replace("\n", " ").strip()
            if len(text) < 160:
                continue
            take = text[:800]
            add("请继续写：" + take[:160], take[160:], 2)
            n += 1
            if n >= cap:
                break

    # 4) 实时时间/天气 + 电脑操作示例
    for q, a, src in synthetic_tool_pairs():
        add(q, a, src)

    # 4b) 程序化推理/代码/逻辑课程（source=4）
    for q, a, src in synthetic_reasoning_pairs():
        add(q, a, src)

    rng.shuffle(pairs)
    # 按内容切分：把 5% 放到验证集；与训练精确重复已由 seen 去除
    n_val = max(200, int(len(pairs) * 0.05))
    rows = []
    for idx, (q, a, src) in enumerate(pairs):
        ids, tg = corpus_mod.encode_sample(tok, q, a, MAX_SEQ)
        if len(ids) < 4:
            continue
        split = 1 if idx < n_val else 0
        rows.append((ids, tg, split, src))
    # 老任务全部进入训练集（保持在旧 10M 能力上回放），验证集只来自新切分，防止泄露
    for ids, tg, _sp, src in old_rows:
        rows.append((ids, tg, 0, src))

    # 近重复过滤：验证行若与任一训练行 5-gram 覆盖率 >=0.8，则降回训练集，保证验证集衡量泛化。
    def grams(seq):
        return {tuple(int(v) for v in seq[i:i + 5]) for i in range(max(0, len(seq) - 4))}

    train_grams = set()
    for ids, _tg, sp, _src in rows:
        if sp == 0:
            train_grams.update(grams(ids))
    kept_val = 0
    filtered_rows = []
    for ids, tg, sp, src in rows:
        if sp == 1:
            g = grams(ids)
            cov = (len(g & train_grams) / len(g)) if g else 0.0
            if cov >= 0.8:
                sp = 0
            else:
                kept_val += 1
        filtered_rows.append((ids, tg, sp, src))
    rows = filtered_rows
    print(json.dumps({"val_after_near_dup_filter": kept_val}))

    N = len(rows)
    ids_arr = np.zeros((N, MAX_SEQ), dtype=np.int16)
    tg_arr = np.full((N, MAX_SEQ), -100, dtype=np.int16)
    lens = np.zeros(N, dtype=np.int16)
    split = np.zeros(N, dtype=np.int8)
    source = np.zeros(N, dtype=np.int8)
    for i, (ids, tg, sp, src) in enumerate(rows):
        L = min(len(ids), MAX_SEQ)
        ids_arr[i, :L] = np.asarray(ids[:L], dtype=np.int16)
        tg_arr[i, :L] = np.asarray(tg[:L], dtype=np.int16)
        lens[i] = L
        split[i] = sp
        source[i] = src
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(OUT_PATH, ids=ids_arr, tg=tg_arr, lens=lens, split=split,
                        source=source, vocab_size=np.array(860), max_seq=np.array(MAX_SEQ),
                        end_id=np.array(tok.special_ids["<|end|>"]))
    stats = {"pairs": int(N), "train": int((split == 0).sum()), "val": int((split == 1).sum()),
             "tokens": int(lens.sum()), "max_len": int(lens.max()), "avg_len": round(float(lens.mean()), 1),
             "buckets": {str(k): int((source == k).sum()) for k in sorted(set(source.tolist()))}}
    print(json.dumps(stats, ensure_ascii=False))


if __name__ == "__main__":
    main()