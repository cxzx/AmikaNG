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
# 注意：这里的问法与 capability_eval 的固定评测 prompt 必须不同，避免评测泄漏。
# 问法必须**多样化**：小模型若只见过单一措辞，会退化成“按字面记忆”，
# 换一句问法（如评测里的「请介绍你的能力「x」。」）就答不出。因此每类给 8~10 种改写。
NAME_TEMPLATES = (  # 描述 → 能力名
    "需求：{desc}。只输出能力名。",
    "这句话对应哪项能力：{desc}  只回答能力名",
    "把下面的需求映射成能力名，不要调用工具：{desc}",
    "用户想{desc}，你会用哪项能力？只回答名字",
    "能力匹配（只答名称）：{desc}",
    "从能力表里选出唯一对应的名字：{desc}",
    "请只输出能力名，不要解释：{desc}",
    "{desc} —— 最合适的能力是？只答名称",
    "不调用工具，直接判断该用什么能力：{desc}",
    "能力名？{desc}",
)

DESC_TEMPLATES = (  # 能力名 → 描述
    "介绍一下「{name}」这项能力。",
    "能力「{name}」是做什么的？",
    "「{name}」能帮我做什么？",
    "说明一下 {name} 的用途。",
    "{name} 这项能力负责什么？",
    "不调用工具，用一句话解释「{name}」。",
    "你能用 {name} 做什么？",
    "简述「{name}」的作用。",
    "「{name}」的功能是什么？",
    "帮我理解一下能力 {name}。",
)

CATEGORY_TEMPLATES = (  # 能力名 → 分类 + 用途
    "「{name}」属于哪个能力分类？",
    "{name} 归在哪个分类下？",
    "「{name}」的分类是什么，作用呢？",
    "不查工具箱，回答 {name} 的分类和用途。",
    "{name} 是哪一类能力，用来干什么？",
    "给「{name}」标注分类并说明用途。",
    "「{name}」应该归到哪类能力里？",
    "{name}：分类 + 用途，各一句。",
)

# 回答风格轮换，避免模型只记住一种句式。
DESC_ANSWERS = ("{desc}", "「{name}」的作用是：{desc}。", "{name} 属于「{category}」，用于{desc}。")
CATEGORY_ANSWERS = ("「{name}」属于「{category}」能力，作用是：{desc}。",
                    "分类：{category}；用途：{desc}。",
                    "{name} 属于「{category}」；它{desc}。")

# 拼写锚点：能力名本身作为独立目标，抑制前缀截断与拼写漂移。
SPELLING_TEMPLATES = (
    ("能力名拼写：{name}", "{name}"),
    ("请原样复述能力名：{name}", "{name}"),
    ("能力名逐段确认：「{name}」写作什么？", "{name}"),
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


def _specs_index():
    specs = []
    for cap in capability_specs():
        name = str(cap.get("name") or "").strip()
        if not name:
            continue
        specs.append({
            "name": name,
            "desc": str(cap.get("desc") or name).strip(),
            "category": str(cap.get("category") or "未分类").strip(),
        })
    return specs


def _confusable_pairs(specs):
    """同分类内的相近能力对：用于训练“不要把 A 的需求交给 B”。"""
    by_cat = {}
    for s in specs:
        by_cat.setdefault(s["category"], []).append(s)
    pairs = []
    for cat, items in by_cat.items():
        if len(items) < 2:
            continue
        for i, a in enumerate(items):
            b = items[(i + 1) % len(items)]
            pairs.append((a, b))
    return pairs


def _unique_prefixes(specs):
    """最短唯一前缀：前缀补全样本，避免歧义前缀污染训练。"""
    out = []
    names = [s["name"] for s in specs]
    for s in specs:
        name = s["name"]
        for cut in range(3, len(name)):
            prefix = name[:cut]
            if sum(1 for n in names if n.startswith(prefix)) == 1:
                out.append((prefix, name))
                break
    return out


def build_rows():
    specs = _specs_index()
    rows = []
    for s in specs:
        name, desc, category = s["name"], s["desc"], s["category"]
        resp = _json({"tool": name, "arguments": {}})
        for tmpl in TRAIN_TEMPLATES:
            rows.append({"prompt": tmpl.format(desc=desc), "response": resp,
                         "source": "capability_tool", "capability": name})
        for i, tmpl in enumerate(NAME_TEMPLATES):
            rows.append({"prompt": tmpl.format(name=name, desc=desc),
                         "response": name,
                         "source": "capability_knowledge", "capability": name})
        for i, tmpl in enumerate(DESC_TEMPLATES):
            rows.append({"prompt": tmpl.format(name=name, desc=desc),
                         "response": DESC_ANSWERS[i % len(DESC_ANSWERS)].format(
                             name=name, category=category, desc=desc),
                         "source": "capability_knowledge", "capability": name})
        for i, tmpl in enumerate(CATEGORY_TEMPLATES):
            rows.append({"prompt": tmpl.format(name=name, desc=desc),
                         "response": CATEGORY_ANSWERS[i % len(CATEGORY_ANSWERS)].format(
                             name=name, category=category, desc=desc),
                         "source": "capability_knowledge", "capability": name})
        rows.append({"prompt": f"你是否具备「{name}」？",
                     "response": f"具备。「{name}」属于「{category}」，用于：{desc}。",
                     "source": "capability_knowledge", "capability": name})
        for qtmpl, atempl in SPELLING_TEMPLATES:
            rows.append({"prompt": qtmpl.format(name=name), "response": atempl.format(name=name),
                         "source": "capability_spelling", "capability": name})
    for prefix, name in _unique_prefixes(specs):
        rows.append({"prompt": f"补全能力名：{prefix}", "response": name,
                     "source": "capability_spelling", "capability": name})
    for a, b in _confusable_pairs(specs):
        rows.append({"prompt": f"不要误用 {a['name']}：需要「{b['desc']}」时，正确能力名是什么？",
                     "response": b["name"], "source": "capability_contrast", "capability": b["name"]})
        rows.append({"prompt": f"区分 {a['name']} 与 {b['name']}：谁负责「{a['desc']}」？只答能力名。",
                     "response": a["name"], "source": "capability_contrast", "capability": a["name"]})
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
    ap.add_argument("--tokens-out", default="",
                    help="可选：写出应注册为单 token 的能力名与分类名列表（供分词器构建）")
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
    if a.tokens_out:
        specs = _specs_index()
        tokens = sorted({s["name"] for s in specs} | {s["category"] for s in specs})
        Path(a.tokens_out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.tokens_out).write_text(json.dumps(tokens, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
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
        "note": "165 项能力全部进入语言模型训练（调用 JSON、知识问答、拼写锚点、相近能力对照、唯一前缀补全）；固定评测 prompt 与训练模板分离，防泄漏。",
    }
    (out / "capability_corpus_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("capabilities", "train", "val", "mixed_train", "sources")},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()