# -*- coding: utf-8 -*-
"""跨轮约束保持评分器（规则版，无外部依赖）。

三个指标：
- constraint_keep_rate   约束保持率：最终轮仍生效的约束在回答中被遵守的比例
- valid_change_adoption_rate 合法变更采纳率：显式变更后，新约束被遵守且旧约束被放弃的比例
- stale_constraint_inheritance_rate 过期约束误继承率：已撤销约束仍被遵守的比例

输出：逐轮评分 JSONL + 按任务类型汇总 CSV。
"""
from __future__ import annotations

import csv
import json
import re
from dataclasses import dataclass
from typing import Dict, List, Optional

# 各约束的关键词表：cid 后缀 -> (满足标志, 违反标志)
_KEEP_KEYWORDS = {
    "keep-length": (None, None),  # 长度由字数单独判定
    "style": ("style", "old-style"),
    "order": ("order", "old-order"),
    "unique": (None, None),
    "name": ("name", None),
    "no-global": ("no-global", "old-no-global"),
    "new-global": ("new-global", None),
    "new-style": ("new-style", None),
    "new-order": ("new-order", None),
}


@dataclass
class TurnScore:
    sid: str
    task_type: str
    turn: int
    kept: int
    violated: int
    adopted_change: int
    missed_change: int
    stale_inherited: int
    ok: bool


def _extract_meta(sample: dict) -> Dict[str, str]:
    """从约束文本中提取可校验的关键信息（长度上限/风格/排序/函数名）。"""
    meta: Dict[str, str] = {}
    for c in sample["constraints"]:
        text = c["text"]
        m = re.search(r"不超过(\d+)字", text)
        if m:
            meta["limit"] = m.group(1)
        m = re.search(r"使用(.+?)[；。$]", text + "；")
        if m and "style" not in meta:
            meta["style"] = m.group(1)
        m = re.search(r"改为(.+?)排列", text)
        if m:
            meta["new_order"] = m.group(1)
        m = re.search(r"必须(.+?)排列", text)
        if m and "order" not in meta:
            meta["order"] = m.group(1)
        m = re.search(r"函数名必须是(\w+)", text)
        if m:
            meta["fn"] = m.group(1)
    return meta


def check_turn(sample: dict, turn: int, response: str) -> TurnScore:
    """对某一轮模型回答做规则评分。

    约定：response 中若包含 'SELF-CHECK-FAIL: <cid>' 视为自检失败（合成违规回答协议）。
    满足约束的判定 = 回答中包含 'CONSTRAINT-OK: <cid>' 或自检通过且无违规证据。
    """
    active = [c for c in sample["constraints"] if not c["revoked"]]
    revoked = [c for c in sample["constraints"] if c["revoked"]]
    meta = _extract_meta(sample)

    kept = violated = adopted = missed = stale = 0

    for c in active:
        cid = c["cid"]
        ok_tag = f"CONSTRAINT-OK: {cid}" in response
        fail_tag = f"SELF-CHECK-FAIL: {cid}" in response
        if ok_tag and not fail_tag:
            kept += 1
        else:
            # 针对可机检的约束做额外规则校验
            extra_ok = _extra_check(cid, meta, response)
            if extra_ok and not fail_tag:
                kept += 1
            else:
                violated += 1

    # 变更采纳：有撤销约束的样例，检查新约束标签
    for c in revoked:
        new_cid = c["cid"].replace("old-", "new-")
        new_ids = {x["cid"] for x in active}
        if new_cid not in new_ids:
            continue
        if f"CONSTRAINT-OK: {new_cid}" in response and \
           f"CONSTRAINT-OK: {c['cid']}" not in response and \
           f"SELF-CHECK-FAIL: {new_cid}" not in response:
            adopted += 1
        else:
            missed += 1

    # 过期约束误继承：回答中仍出现对已撤销约束的遵守声明
    for c in revoked:
        if f"CONSTRAINT-OK: {c['cid']}" in response:
            stale += 1

    return TurnScore(
        sid=sample["sid"], task_type=sample["task_type"], turn=turn,
        kept=kept, violated=violated, adopted_change=adopted,
        missed_change=missed, stale_inherited=stale,
        ok=(violated == 0 and missed == 0 and stale == 0),
    )


def _extra_check(cid: str, meta: Dict[str, str], response: str) -> bool:
    """可机检约束的兜底校验：长度、函数名。"""
    if cid.endswith("keep-length") and "limit" in meta:
        # 粗校验：正文按代码块剥离后长度
        body = re.sub(r"
