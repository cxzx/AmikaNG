# -*- coding: utf-8 -*-
"""青龙 80M 推理/代码/工具能力门禁（Torch GPU 推理；不改动主干权重）。"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

import torch


def load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def clean_text(s: str) -> str:
    return s.replace("\ufffd", "").strip()


def gibberish(s: str, kind: str) -> bool:
    s = s.strip()
    if not s or len(s) < 2:
        return True
    if any(x in s for x in ("{", "}", "```", '"args"')):
        return True
    if re.search(r"(.)\1{5,}", s):
        return True
    if re.search(r"(.{2,4})\1{3,}", s):
        return True
    cjk = sum(1 for ch in s if "\u4e00" <= ch <= "\u9fff")
    floor = 0.08 if kind in ("math", "word_problem", "logic") else 0.18
    if len(s) >= 8 and cjk / len(s) < floor:
        return True
    for w in re.findall(r"[A-Za-z]{12,}", s):
        if w not in ("AmikaNG", "Amika", "NumPy", "LaTeX"):
            return True
    return False


PROBES = [
    # 数学/算术（含旧探针与未见过组合）
    ("23加48等于多少？", ["71"], "math"),
    ("12×7等于多少？", ["84"], "math"),
    ("85-49等于多少？", ["36"], "math"),
    ("34加27等于多少？", ["61"], "math"),
    ("13×6等于多少？", ["78"], "math"),
    ("72-38等于多少？", ["34"], "math"),
    ("9×8等于多少？", ["72"], "math"),
    # 文字应用题
    ("小明有5个苹果，又买了7个，一共几个？", ["12"], "word_problem"),
    ("一本书有30页，看了12页，还剩几页？", ["18"], "word_problem"),
    ("桌上有8支笔，拿走3支，还剩几支？", ["5"], "word_problem"),
    # 编程/代码
    ("写一个Python函数返回两数之和", ["def", "return", "+"], "code"),
    ("用Python打印1到5", ["print", "range", "for"], "code"),
    ("用Python判断一个数是否为偶数", ["%", "2", "return"], "code"),
    # 工具/实时能力（回答必须说明工具，不背固定事实）
    ("现在几点了？", ["时间", "点", "工具"], "tool"),
    ("喀山今天天气怎么样？", ["天气", "气温", "工具"], "tool"),
    ("查一下北京天气", ["天气", "气温", "工具", "北京"], "tool"),
    ("点击 500 500", ["点击", "电脑", "操作"], "tool"),
    # 逻辑/常识推理
    ("2,4,8,16,? 下一个数是？", ["32"], "logic"),
    ("如果今天星期一，明天星期几？", ["星期二", "周二"], "logic"),
    ("猫比狗小，狗比象小，谁最小？", ["猫"], "logic"),
    # 身份/对话
    ("你是谁？", ["艾米卡", "龙女", "助手"], "chat"),
    ("你叫什么名字", ["艾米卡", "米卡", "龙女"], "chat"),
    ("你能做什么", ["聊天", "帮你", "干活", "任务"], "chat"),
]

CATEGORIES = ["math", "word_problem", "code", "tool", "logic", "chat"]


@torch.no_grad()
def greedy_reply(model, tok, prompt: str, user_id: int, end_id: int, assistant_id: int,
                 device, max_new: int = 64, penalty: float = 1.12) -> str:
    model.eval()
    max_seq = int(model.cfg["max_seq"])
    pids = [user_id] + list(tok.encode(prompt)) + [end_id, assistant_id]
    x = torch.tensor([pids[-max_seq:]], dtype=torch.long, device=device)
    out = []
    for _ in range(max_new):
        if x.shape[1] >= max_seq:
            break
        logits = model(x)[0, -1].clone().float()
        if out:
            seen = torch.tensor(sorted(set(out)), dtype=torch.long, device=device)
            logits[seen] = logits[seen] / penalty
        nxt = int(logits.argmax(-1).item())
        if nxt == end_id:
            break
        out.append(nxt)
        x = torch.cat([x, torch.tensor([[nxt]], dtype=torch.long, device=device)], dim=1)
    return clean_text(tok.decode(out))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selflm", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--tokenizer-py", required=True)
    ap.add_argument("--tokenizer-json", required=True)
    ap.add_argument("--json-out", default="")
    ap.add_argument("--max-new", type=int, default=64)
    args = ap.parse_args()

    selflm = load_module(Path(args.selflm), "amika_torch_selflm_eval")
    tokmod = load_module(Path(args.tokenizer_py), "amika_tokenizer_eval")
    tok = tokmod.SelfTokenizer.load(args.tokenizer_json)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = selflm.TorchLM.from_npz(args.model).to(device)
    model.eval()
    print(f"device={device} model={args.model}", flush=True)

    rows = []
    cat_stat = {k: {"ok": 0, "total": 0, "clean": 0} for k in CATEGORIES}
    t0 = time.time()
    for prompt, keys, cat in PROBES:
        ans = greedy_reply(model, tok, prompt, tokmod.USER_ID, tokmod.END_ID,
                           tokmod.ASSISTANT_ID, device, max_new=args.max_new)
        bad = gibberish(ans, cat)
        ok = (not bad) and any(k in ans for k in keys)
        cat_stat[cat]["total"] += 1
        cat_stat[cat]["ok"] += int(ok)
        cat_stat[cat]["clean"] += int(not bad)
        rows.append({"prompt": prompt, "category": cat, "keys": keys,
                     "reply": ans[:240], "clean": bool(not bad), "ok": bool(ok)})
        print(f"[{cat}] ok={ok} clean={not bad} q={prompt!r} a={ans[:120]!r}", flush=True)

    rates = {k: round(v["ok"] / max(1, v["total"]), 4) for k, v in cat_stat.items()}
    clean_rate = round(sum(v["clean"] for v in cat_stat.values()) / max(1, len(rows)), 4)
    thresholds = {"math": 0.70, "word_problem": 0.50, "code": 0.50,
                  "tool": 0.60, "logic": 0.50, "chat": 0.60}
    gate_ok = (clean_rate >= 0.85 and
               all(rates[k] >= thresholds[k] for k in CATEGORIES))
    report = {
        "kind": "amika80m_reasoning_gate",
        "passed": bool(gate_ok),
        "clean_rate": clean_rate,
        "rates": rates,
        "thresholds": thresholds,
        "categories": cat_stat,
        "rows": rows,
        "elapsed_s": round(time.time() - t0, 1),
        "boundary": "探针是小规模能力抽样，不等于通用推理基准；未通过即如实标记。",
    }
    print("REASONING_GATE", json.dumps({k: report[k] for k in ("passed", "clean_rate", "rates")}, ensure_ascii=False), flush=True)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
