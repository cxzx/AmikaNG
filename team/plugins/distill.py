# -*- coding: utf-8 -*-
"""本地模型蒸馏插件（team\plugins\distill.py）

作用：把青龙研发组里已验证的强模型产出 + 现调教师模型生成的数据，整理成 Qwen2.5-3B
（本地 deepseek-local-1/2）可用的 SFT 蒸馏数据集，并导出 Colab 可跑的 LoRA 训练脚本。

数据统一为 JSONL（每行 ChatML messages）：
  {"messages":[{"role":"system","content":"..."},{"role":"user","content":"..."},{"role":"assistant","content":"..."}],
   "source":"board:Txxx"|"teacher:模型", "quality":"landed"|"teacher", "teacher":"...", "created":"..."}

CLI（team 目录下）：
  python plugins\\distill.py harvest                    # 从 board 已验收任务里收割蒸馏样本
  python plugins\\distill.py generate "提示词" --teacher glm-5.3-flash
  python plugins\\distill.py generate --prompt-file prompts.txt --teacher claude-opus-5.5
  python plugins\\distill.py export                     # 写 train/valid.jsonl + train_lora_colab.py + README
  python plugins\\distill.py status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEAM = HERE.parent
BOARD = TEAM / "board.json"
OUT = TEAM / "local_distill"
DATASET = OUT / "dataset.jsonl"
SYSTEM = ("你是 AmikaNG 青龙研发组本地模型（Qwen2.5-3B-Instruct），遵循团队规矩："
          "实事求是、能落盘就给文件、缺资料先查本地库再联网、不编造来源与数据。")
BAD = ("HTTP 503", "超时", "timed out", "空回复", "模型调用失败", "无法读取本机", "== 落盘失败 ==")
GW = "http://127.0.0.1:5800/v1/chat/completions"


def _now():
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


def _secrets():
    vals = []
    try:
        sf = json.loads((TEAM / "secrets" / "xueshu789.json").read_text(encoding="utf-8"))
        for k in ("username", "password"):
            if sf.get(k):
                vals.append(str(sf[k]))
    except Exception:  # noqa: BLE001
        pass
    return vals


def _scrub(text: str) -> str:
    s = str(text or "")
    for v in _secrets():
        if v and len(v) >= 4:
            s = s.replace(v, "***")
    # 卡号/密码类长数字串脱敏
    s = re.sub(r"(?<!\d)\d{9,12}(?!\d)", "***", s)
    return s.strip()


def _hash(msgs) -> str:
    return hashlib.sha1(json.dumps(msgs, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


def load_rows():
    if not DATASET.exists():
        return []
    out = []
    for line in DATASET.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            out.append(json.loads(line))
        except Exception:  # noqa: BLE001
            continue
    return out


def have_hashes():
    return {r.get("hash") for r in load_rows() if r.get("hash")}


def append_rows(rows):
    OUT.mkdir(parents=True, exist_ok=True)
    with DATASET.open("a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")


def make_row(user, assistant, source, quality, teacher=""):
    msgs = [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": user[:4000]},
        {"role": "assistant", "content": assistant[:12000]},
    ]
    row = {"messages": msgs, "source": source, "quality": quality, "teacher": teacher, "created": _now()}
    row["hash"] = _hash(msgs)
    return row


def harvest(min_chars=80, max_chars=4000, limit=500):
    """从 board 里已 done 且带落盘痕迹/实质内容的任务收割样本。"""
    if not BOARD.exists():
        raise SystemExit("board.json 不存在")
    board = json.loads(BOARD.read_text(encoding="utf-8", errors="replace"))
    seen = have_hashes()
    added, skipped = 0, 0
    rows = []
    for t in board.get("tasks", []):
        if added >= limit:
            break
        if t.get("status") != "done":
            continue
        res = _scrub(t.get("result") or "")
        if len(res) < min_chars or len(res) > max_chars:
            skipped += 1
            continue
        if any(b in res for b in BAD):
            skipped += 1
            continue
        title = (t.get("title") or "").strip()
        detail = re.sub(r"\s+", " ", t.get("detail") or "").strip()
        user = f"任务：{title}\n要求：{detail[:1000]}"
        row = make_row(user, res, f"board:{t.get('id')}", "landed", teacher="team")
        if row["hash"] in seen:
            skipped += 1
            continue
        seen.add(row["hash"])
        rows.append(row)
        added += 1
    if rows:
        append_rows(rows)
    return {"added": added, "skipped": skipped}


def teacher_call(teacher: str, prompt: str, max_tokens=1200, timeout=180):
    body = {
        "model": teacher,
        "messages": [
            {"role": "system", "content": "你是资深教师模型，请给出准确、结构化、可直接落盘的中文回答；涉及事实时给出来源或明确写未实测。"},
            {"role": "user", "content": prompt},
        ],
        "max_tokens": int(max_tokens),
        "temperature": 0.4,
        "stream": False,
    }
    if teacher.startswith("glm"):
        body["thinking"] = {"type": "disabled"}
    req = urllib.request.Request(GW, data=json.dumps(body).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", "Authorization": "Bearer amika-local"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8", "replace"))
    text = ((data.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    return text.strip()


def generate(prompts, teacher="deepseek-v4.1-flash", max_tokens=1200):
    seen = have_hashes()
    rows, fails = [], []
    for p in prompts:
        p = p.strip()
        if not p:
            continue
        try:
            ans = _scrub(teacher_call(teacher, p, max_tokens=max_tokens))
        except Exception as e:  # noqa: BLE001
            fails.append(f"{p[:30]}: {e}")
            continue
        if len(ans) < 30 or any(b in ans for b in BAD):
            fails.append(f"{p[:30]}: 教师输出质量不合格(len={len(ans)})")
            continue
        row = make_row(p, ans, f"teacher:{teacher}", "teacher", teacher=teacher)
        if row["hash"] in seen:
            continue
        seen.add(row["hash"])
        rows.append(row)
    if rows:
        append_rows(rows)
    return {"added": len(rows), "failed": fails[:5]}


COLAB_SCRIPT = r'''# -*- coding: utf-8 -*-
"""青龙研发组：Qwen2.5-3B-Instruct LoRA 蒸馏训练（Colab Pro / 单卡 16G 即可）。
用法：把 dataset.jsonl 一起上传到 Colab，然后运行本脚本；训练完合并 LoRA 并导出 GGUF。
"""
import json, os, torch
from datasets import Dataset
from peft import LoraConfig, get_peft_model
from transformers import AutoModelForCausalLM, AutoTokenizer, TrainingArguments, Trainer

MODEL = os.environ.get("BASE_MODEL", "Qwen/Qwen2.5-3B-Instruct")
DATA = os.environ.get("DATA", "train.jsonl")
OUT = os.environ.get("OUT", "qwen25-3b-lora")

tok = AutoTokenizer.from_pretrained(MODEL, trust_remote_code=True)
model = AutoModelForCausalLM.from_pretrained(MODEL, torch_dtype=torch.bfloat16, device_map="auto")
model = get_peft_model(model, LoraConfig(r=16, lora_alpha=32, lora_dropout=0.05, bias="none",
    task_type="CAUSAL_LM", target_modules=["q_proj","k_proj","v_proj","o_proj","gate_proj","up_proj","down_proj"]))

rows = [json.loads(l) for l in open(DATA, encoding="utf-8") if l.strip()]
def fmt(r):
    text = tok.apply_chat_template(r["messages"], tokenize=False, add_generation_prompt=False)
    ids = tok(text, truncation=True, max_length=2048)
    ids["labels"] = ids["input_ids"].copy()
    return ids
ds = Dataset.from_list(rows).map(fmt, remove_columns=["messages","source","quality","teacher","created","hash"])

args = TrainingArguments(output_dir=OUT, num_train_epochs=2, per_device_train_batch_size=1,
    gradient_accumulation_steps=8, learning_rate=1e-4, logging_steps=5, save_steps=100,
    bf16=True, gradient_checkpointing=True, report_to=[])
Trainer(model=model, args=args, train_dataset=ds).train()
model.save_pretrained(OUT + "/adapter"); tok.save_pretrained(OUT + "/adapter")
print("训练完成，adapter 在", OUT + "/adapter")
# 合并：model = model.merge_and_unload(); model.save_pretrained(OUT + "/merged")
# 转 GGUF：!git clone https://github.com/ggerganov/llama.cpp && pip install -r llama.cpp/requirements.txt
#   python llama.cpp/convert_hf_to_gguf.py OUT/merged --outfile qwen25-3b-distill-f16.gguf
#   ./llama-quantize qwen25-3b-distill-f16.gguf qwen25-3b-distill-q4_k_m.gguf Q4_K_M
# 回本机：备份 D:\\AmikaNG\\models\\qwen2.5-3b-instruct-q4_k_m.gguf 后替换，并跑 benchmark 对比。
'''


def export(seed=42, valid_ratio=0.1):
    rows = load_rows()
    if not rows:
        return {"ok": False, "error": "dataset.jsonl 为空，先跑 harvest/generate"}
    import random
    random.Random(seed).shuffle(rows)
    n_valid = max(1, int(len(rows) * valid_ratio)) if len(rows) >= 10 else 0
    valid, train = rows[:n_valid], rows[n_valid:]
    OUT.mkdir(parents=True, exist_ok=True)
    for name, rs in (("train.jsonl", train), ("valid.jsonl", valid)):
        with (OUT / name).open("w", encoding="utf-8") as f:
            for r in rs:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (OUT / "train_lora_colab.py").write_text(COLAB_SCRIPT, encoding="utf-8")
    readme = (
        "# 本地模型蒸馏包（Qwen2.5-3B-Instruct）\n\n"
        f"- 样本总数：{len(rows)}（train {len(train)} / valid {len(valid)}）\n"
        f"- 数据文件：`dataset.jsonl`、`train.jsonl`、`valid.jsonl`\n\n"
        "## 用法\n"
        "1. 在 team 目录执行 `python plugins\\distill.py harvest` 收割团队已验收产出；\n"
        "   需要更多特定能力时用 `python plugins\\distill.py generate \"问题或任务\" --teacher <教师模型>`。\n"
        "2. `python plugins\\distill.py export` 生成训练包。\n"
        "3. 上传 `train.jsonl`+`train_lora_colab.py` 到 Colab Pro 运行（GPU 环境），产出 LoRA adapter；\n"
        "   合并后转 GGUF Q4_K_M（脚本末尾有命令注释）。\n"
        "4. 本机备份 `D:\\AmikaNG\\models\\qwen2.5-3b-instruct-q4_k_m.gguf` 后替换，跑 benchmark 对比；\n"
        "   变差就回滚。训练前确认数据已脱敏（插件已自动替换卡密/长数字串）。\n"
    )
    (OUT / "README.md").write_text(readme, encoding="utf-8")
    return {"ok": True, "total": len(rows), "train": len(train), "valid": len(valid),
            "out": str(OUT), "files": ["train.jsonl", "valid.jsonl", "train_lora_colab.py", "README.md"]}


def status():
    rows = load_rows()
    by_src, by_teacher = {}, {}
    for r in rows:
        k = str(r.get("source", "?")).split(":")[0]
        by_src[k] = by_src.get(k, 0) + 1
        t = r.get("teacher") or "?"
        by_teacher[t] = by_teacher.get(t, 0) + 1
    return {"total": len(rows), "by_source": by_src, "by_teacher": by_teacher,
            "dataset": str(DATASET), "exists": DATASET.exists(),
            "train_exported": (OUT / "train.jsonl").exists()}


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd")
    p_h = sub.add_parser("harvest"); p_h.add_argument("--min-chars", type=int, default=80); p_h.add_argument("--max-chars", type=int, default=4000); p_h.add_argument("--limit", type=int, default=500)
    p_g = sub.add_parser("generate"); p_g.add_argument("prompt", nargs="?", default=""); p_g.add_argument("--prompt-file", default=""); p_g.add_argument("--teacher", default="deepseek-v4.1-flash"); p_g.add_argument("--max-tokens", type=int, default=1200)
    p_e = sub.add_parser("export")
    sub.add_parser("status")
    a = ap.parse_args()
    cmd = a.cmd or "status"
    if cmd == "harvest":
        print(json.dumps(harvest(a.min_chars, a.max_chars, a.limit), ensure_ascii=False))
    elif cmd == "generate":
        ps = []
        if a.prompt:
            ps.append(a.prompt)
        if a.prompt_file:
            ps += [l for l in Path(a.prompt_file).read_text(encoding="utf-8", errors="replace").splitlines() if l.strip()]
        if not ps:
            raise SystemExit("generate 需要 prompt 或 --prompt-file")
        print(json.dumps(generate(ps, teacher=a.teacher, max_tokens=a.max_tokens), ensure_ascii=False))
    elif cmd == "export":
        print(json.dumps(export(), ensure_ascii=False))
    else:
        print(json.dumps(status(), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()