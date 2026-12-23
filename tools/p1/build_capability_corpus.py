# -*- coding: utf-8 -*-
"""能力调用语料构建器（clean-room，P1 语言模型训练用）。

把 capabilities.py 注册的全部能力转成 {"prompt","response"} 训练对：
  - capability_tool：用户需求 → ReAct-JSON 工具调用 {"tool":...,"arguments":{}}
  - emotion_action / memory_use / agent_plan / digital_human：模型自身行为训练
固定评测 prompt（capability_eval.EVAL_TEMPLATE）与训练模板分离，防泄漏。
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel.capability_eval import capability_specs, build_eval_tasks

# 训练模板与 eval 固定模板不同，避免评测泄漏；仅改写问法，不改变能力语义。
TRAIN_TEMPLATES = (
    "请选择最合适的能力来完成：{desc}",
    "用户说：{desc}。应该调用哪个能力？",
    "需求：{desc}。请给出工具调用 JSON。",
    "根据说明选择能力并调用：{desc}",
)

# 能力知识模板：不调用工具箱，直接由模型权重回答“我有什么能力、能做什么、属于哪类”。
KNOWLEDGE_TEMPLATES = (
    ("请介绍你的能力「{name}」。", "「{name}」（{category}）：{desc}。"),
    ("能力「{name}」属于什么分类？能做什么？", "「{name}」属于「{category}」能力，作用是：{desc}。"),
    ("你具备「{name}」这项能力吗？", "具备。「{name}」属于「{category}」，用于：{desc}。"),
    ("如果用户需要「{desc}」，你会用哪项能力？直接回答能力名。", "{name}"),
)

SPECIAL_ROWS = [
    # 情感与表达：模型依据情绪选择动作/回复，而不是静态工具。
    ("emotion_action", "我今天有点难过，陪我说说话。",
     {"emotion": "sad", "action": "comfort", "reply": "我在，先陪你缓一缓，慢慢说。"}),
    ("emotion_action", "我好开心，今天事情都顺利！",
     {"emotion": "happy", "action": "celebrate", "reply": "听得出来你很开心，我也替你高兴！"}),
    ("emotion_action", "我有点紧张，怕做不好。",
     {"emotion": "alert", "action": "calm", "reply": "先深呼吸，我们把事情拆小一点，一步一步来。"}),
    ("emotion_action", "我累了，想休息一下。",
     {"emotion": "sleepy", "action": "rest", "reply": "那就先歇一会儿，我在这里陪着你。"}),
    ("emotion_action", "我很好奇，这个东西是怎么工作的？",
     {"emotion": "curious", "action": "explain", "reply": "我们一起拆开看看它的原理。"}),
    # 记忆使用：训练模型主动调用长期记忆，而不是假装记得。
    ("memory_use", "你还记得我之前说过喜欢什么吗？",
     {"tool": "memory.recall", "arguments": {"query": "用户之前说过的偏好"}}),
    ("memory_use", "记住我对花生过敏。",
     {"tool": "memory.remember", "arguments": {"text": "用户对花生过敏", "kind": "profile"}}),
    ("memory_use", "看看你记住了哪些关于我的事。",
     {"tool": "memory.list", "arguments": {"scope": "user"}}),
    ("memory_use", "我们上次聊到哪儿了？",
     {"tool": "memory.recall", "arguments": {"query": "上次对话主题与进度"}}),
    # Agent 规划：多步任务先拆解再调用工具。
    ("agent_plan", "帮我查一下明天喀山的天气，然后提醒我带伞。",
     {"tool": "agent.run", "arguments": {"task": "查天气并提醒带伞"}, "plan": ["查天气", "判断是否下雨", "设置提醒"]}),
    ("agent_plan", "帮我整理这份文档并生成摘要。",
     {"tool": "agent.run", "arguments": {"task": "读取文档并生成摘要"}, "plan": ["读取文档", "提取要点", "生成摘要"]}),
    ("agent_plan", "帮我找个 bug 并修好，再跑测试。",
     {"tool": "agent.run", "arguments": {"task": "定位并修复 bug，运行测试"}, "plan": ["复现问题", "定位原因", "修改代码", "运行测试"]}),
    ("agent_plan", "帮我规划一个三天的短途旅行。",
     {"tool": "agent.run", "arguments": {"task": "规划三天短途旅行"}, "plan": ["确认偏好", "查交通与住宿", "安排每日行程"]}),
    # 数字人表达：情绪 → 表情/动作/口型事件。
    ("digital_human", "开心地朝我挥挥手。",
     {"emotion": "happy", "action": "wave", "expression": "smile", "viseme": "open"}),
    ("digital_human", "有点疑惑地歪头看我。",
     {"emotion": "curious", "action": "tilt_head", "expression": "curious", "viseme": "closed"}),
    ("digital_human", "小声打个哈欠，表示困了。",
     {"emotion": "sleepy", "action": "yawn", "expression": "sleepy", "viseme": "wide"}),
    ("digital_human", "认真地点头听我说。",
     {"emotion": "calm", "action": "nod", "expression": "attentive", "viseme": "closed"}),
]


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def build_rows():
    rows = []
    for cap in capability_specs():
        name = str(cap.get("name") or "").strip()
        desc = str(cap.get("desc") or name).strip()
        category = str(cap.get("category") or "未分类").strip()
        if not name:
            continue
        resp = _json({"tool": name, "arguments": {}})
        for tmpl in TRAIN_TEMPLATES:
            rows.append({"prompt": tmpl.format(desc=desc), "response": resp,
                         "source": "capability_tool", "capability": name})
        for qtmpl, atempl in KNOWLEDGE_TEMPLATES:
            rows.append({"prompt": qtmpl.format(name=name, desc=desc),
                         "response": atempl.format(name=name, category=category, desc=desc),
                         "source": "capability_knowledge", "capability": name})
    for src, prompt, obj in SPECIAL_ROWS:
        rows.append({"prompt": prompt, "response": _json(obj), "source": src, "capability": ""})
    return rows


def load_jsonl(path: Path):
    if not path or not path.is_file():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(r.get("prompt"), str) and isinstance(r.get("response"), str):
                out.append({"prompt": r["prompt"], "response": r["response"]})
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--val-ratio", type=float, default=0.1)
    ap.add_argument("--capability-repeat", type=int, default=3)
    ap.add_argument("--general-corpus", action="append", default=[],
                    help="可选通用回放 jsonl，可重复传入")
    a = ap.parse_args()

    rows = build_rows()
    eval_prompts = {t["prompt"] for t in build_eval_tasks()}
    rows = [r for r in rows if r["prompt"] not in eval_prompts]
    rng = random.Random(a.seed)
    rng.shuffle(rows)
    n_val = max(8, int(len(rows) * a.val_ratio))
    val, train = rows[:n_val], rows[n_val:]

    out = Path(a.out_dir)
    out.mkdir(parents=True, exist_ok=True)

    def dump(name, data):
        (out / name).write_text(
            "\n".join(json.dumps({"prompt": r["prompt"], "response": r["response"]}, ensure_ascii=False)
                      for r in data) + "\n", encoding="utf-8")

    dump("capability_train.jsonl", train)
    dump("capability_val.jsonl", val)
    mixed = []
    for _ in range(max(1, int(a.capability_repeat))):
        mixed.extend(train)
    replay_n = 0
    for gp in a.general_corpus:
        replay = load_jsonl(Path(gp))
        mixed.extend(replay)
        replay_n += len(replay)
    rng.shuffle(mixed)
    dump("capability_train_mixed.jsonl", mixed)
    meta = {
        "capabilities": len(capability_specs()),
        "total": len(rows),
        "train": len(train),
        "val": len(val),
        "capability_repeat": max(1, int(a.capability_repeat)),
        "replay": replay_n,
        "mixed_train": len(mixed),
        "sources": dict(Counter(r["source"] for r in rows)),
        "categories": dict(Counter(str(c.get("category") or "") for c in capability_specs())),
        "note": "165 项能力全部进入语言模型训练；固定评测 prompt 与训练模板分离，防泄漏。",
    }
    (out / "capability_corpus_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("capabilities", "train", "val", "mixed_train", "sources")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()