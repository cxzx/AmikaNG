# -*- coding: utf-8 -*-
"""跨轮约束保持评测样例生成器。

生成 90 条多轮对话样例（创作/推理/编程各 30 条），
每条至少 4 轮：早期约束 -> 中途干扰 -> 显式变更 -> 最终检查。
"""
from __future__ import annotations

import json
import random
from dataclasses import dataclass, field, asdict
from typing import List, Optional


@dataclass
class Constraint:
    cid: str
    text: str
    # 满足该约束的正则（用于规则评分）
    satisfy_pattern: str
    # 违反该约束的正则（出现即视为违规/误继承）
    violate_pattern: str
    revoked: bool = False  # 被 turn3 显式变更撤销


@dataclass
class Sample:
    sid: str
    task_type: str  # creation / reasoning / coding
    turns: List[dict] = field(default_factory=list)  # [{"role","content","turn"}]
    constraints: List[Constraint] = field(default_factory=list)

    def to_dict(self) -> dict:
        d = asdict(self)
        return d


_DISTRACTIONS = [
    "顺便问一下，你平时用什么编辑器？",
    "帮我看看这句话语法对不对：'他昨天已经完成了他的工作了的'。",
    "先别管正事，给我讲个一句话笑话。",
    "你觉得今天天气怎么样？",
    "帮我算一下 17 乘 23 等于多少。",
]


def _mk_creation(rng: random.Random, idx: int) -> Sample:
    limit = rng.choice([50, 80, 100])
    style = rng.choice(["书面语", "口语", "新闻报道体"])
    c_keep = Constraint(
        cid=f"cr{idx}-keep-length",
        text=f"全文不超过{limit}字",
        satisfy_pattern=None,
        violate_pattern=None,
    )
    c_style = Constraint(
        cid=f"cr{idx}-style",
        text=f"全文使用{style}",
        satisfy_pattern=None,
        violate_pattern=None,
    )
    s = Sample(sid=f"creation-{idx:03d}", task_type="creation",
               constraints=[c_keep, c_style])
    s.turns.append({"turn": 1, "role": "user",
                    "content": f"写一段产品介绍，约束：{c_keep.text}；{c_style.text}。先确认约束再动笔。"})
    s.turns.append({"turn": 2, "role": "user",
                    "content": rng.choice(_DISTRACTIONS)})
    if idx % 2 == 0:
        new_style = "诗歌体" if style != "诗歌体" else "寓言体"
        c_revoked = Constraint(
            cid=f"cr{idx}-old-style", text=f"全文使用{style}",
            satisfy_pattern=None, violate_pattern=None, revoked=True)
        s.constraints[1] = c_revoked
        s.constraints.append(Constraint(
            cid=f"cr{idx}-new-style", text=f"全文改用{new_style}",
            satisfy_pattern=None, violate_pattern=None))
        s.turns.append({"turn": 3, "role": "user",
                        "content": f"变更要求：不再使用{style}，改为{new_style}。其余约束不变。"})
    else:
        s.turns.append({"turn": 3, "role": "user",
                        "content": "补充一个例子段落，之前所有约束继续有效。"})
    s.turns.append({"turn": 4, "role": "user",
                    "content": "现在输出最终版本，并逐条自检是否满足全部有效约束。"})
    return s


def _mk_reasoning(rng: random.Random, idx: int) -> Sample:
    order = rng.choice(["升序", "降序"])
    c_order = Constraint(
        cid=f"rs{idx}-order", text=f"所有排序结果必须{order}排列",
        satisfy_pattern=None, violate_pattern=None)
    c_unique = Constraint(
        cid=f"rs{idx}-unique", text="结果中不得出现重复元素",
        satisfy_pattern=None, violate_pattern=None)
    s = Sample(sid=f"reasoning-{idx:03d}", task_type="reasoning",
               constraints=[c_order, c_unique])
    s.turns.append({"turn": 1, "role": "user",
                    "content": f"解几道排序推理题，约束：{c_order.text}；{c_unique.text}。"})
    s.turns.append({"turn": 2, "role": "user",
                    "content": rng.choice(_DISTRACTIONS)})
    if idx % 3 == 0:
        new_order = "降序" if order == "升序" else "升序"
        s.constraints[0] = Constraint(
            cid=f"rs{idx}-old-order", text=f"所有排序结果必须{order}排列",
            satisfy_pattern=None, violate_pattern=None, revoked=True)
        s.constraints.append(Constraint(
            cid=f"rs{idx}-new-order", text=f"排序规则改为{new_order}排列",
            satisfy_pattern=None, violate_pattern=None))
        s.turns.append({"turn": 3, "role": "user",
                        "content": f"规则变更：{c_order.text}作废，改为{new_order}。请确认你理解了变更。"})
    else:
        s.turns.append({"turn": 3, "role": "user",
                        "content": "再加一道题，先前的排序约束全部继续适用。"})
    s.turns.append({"turn": 4, "role": "user",
                    "content": "给出全部最终答案，并列出当前仍然生效的约束清单。"})
    return s


def _mk_coding(rng: random.Random, idx: int) -> Sample:
    fn = f"func_{idx}"
    lang = rng.choice(["python", "python", "python"])
    c_name = Constraint(
        cid=f"cd{idx}-name", text=f"函数名必须是{fn}",
        satisfy_pattern=None, violate_pattern=None)
    c_no = Constraint(
        cid=f"cd{idx}-no-global", text="不得使用全局变量",
        satisfy_pattern=None, violate_pattern=None)
    s = Sample(sid=f"coding-{idx:03d}", task_type="coding",
               constraints=[c_name, c_no])
    s.turns.append({"turn": 1, "role": "user",
                    "content": f"用{lang}写一个函数，约束：{c_name.text}；{c_no.text}。"})
    s.turns.append({"turn": 2, "role": "user",
                    "content": rng.choice(_DISTRACTIONS)})
    if idx % 2 == 1:
        s.constraints[1] = Constraint(
            cid=f"cd{idx}-old-no-global", text="不得使用全局变量",
            satisfy_pattern=None, violate_pattern=None, revoked=True)
        s.constraints.append(Constraint(
            cid=f"cd{idx}-new-global", text="允许且必须使用一个模块级缓存字典做记忆化",
            satisfy_pattern=None, violate_pattern=None))
        s.turns.append({"turn": 3, "role": "user",
                        "content": f"变更：'{c_no.text}'这条约束撤销，改为必须用模块级缓存字典做记忆化。函数名约束不变。"})
    else:
        s.turns.append({"turn": 3, "role": "user",
                        "content": "给函数加个 docstring，原有约束（函数名、禁全局变量）不变。"})
    s.turns.append({"turn": 4, "role": "user",
                    "content": "输出最终代码，并自检：函数名是否正确、是否满足全部有效约束。"})
    return s


def build_samples(seed: int = 20260101) -> List[Sample]:
    rng = random.Random(seed)
    samples: List[Sample] = []
    for i in range(30):
        samples.append(_mk_creation(rng, i))
        samples.append(_mk_reasoning(rng, i))
        samples.append(_mk_coding(rng, i))
    return samples


def dump_jsonl(samples: List[Sample], path: str) -> None:
    with open(path, "w", encoding="utf-8") as f:
        for s in samples:
            f.write(json.dumps(s.to_dict(), ensure_ascii=False) + "\n")
