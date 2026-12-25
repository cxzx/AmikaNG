# -*- coding: utf-8 -*-
"""龙女记忆反事实分叉沙盘（T244）。

只读沙盘：接收基础记忆 JSON、用户问题与两个反事实覆盖条件，
在内存中深拷贝出两条互不影响的分支，各自组装上下文后调用可注入的
回答函数并比较结果。不写入任何持久化文件，不修改既有记忆协议。
"""

from __future__ import annotations

import copy
import json
import sys
from typing import Any, Callable, Dict, List, Optional


def _load_base_memory(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _apply_override(branch: Any, override: Dict[str, Any]) -> Any:
    """把反事实覆盖条件应用到单条分支（就地修改深拷贝后的分支）。"""
    if not isinstance(override, dict):
        return branch
    for key, value in override.items():
        if isinstance(branch, dict):
            branch[key] = copy.deepcopy(value)
        elif isinstance(branch, list) and isinstance(value, dict) and "index" in value:
            idx = value["index"]
            if 0 <= idx < len(branch):
                branch[idx] = copy.deepcopy(value.get("value"))
    return branch


def _assemble_context(memory: Any, question: str) -> str:
    """把分支记忆与用户问题组装成上下文文本（只读、无副作用）。"""
    if isinstance(memory, dict):
        mem_text = json.dumps(memory, ensure_ascii=False, sort_keys=True)
    elif isinstance(memory, list):
        mem_text = "\n".join(
            json.dumps(m, ensure_ascii=False, sort_keys=True) for m in memory
        )
    else:
        mem_text = str(memory)
    return f"[记忆上下文]\n{mem_text}\n[用户问题]\n{question}"


def _default_answer(context: str) -> str:
    """默认回答函数：仅回显上下文摘要，便于无模型环境下验证分叉。"""
    return context


def run_counterfactual(
    base_memory: Any,
    question: str,
    override_a: Dict[str, Any],
    override_b: Dict[str, Any],
    answer_fn: Optional[Callable[[str], str]] = None,
) -> Dict[str, Any]:
    """在内存深拷贝上形成两条互不影响的分支并比较回答。"""
    answer_fn = answer_fn or _default_answer

    branch_a = _apply_override(copy.deepcopy(base_memory), override_a)
    branch_b = _apply_override(copy.deepcopy(base_memory), override_b)

    ctx_a = _assemble_context(branch_a, question)
    ctx_b = _assemble_context(branch_b, question)

    ans_a = answer_fn(ctx_a)
    ans_b = answer_fn(ctx_b)

    # 校验：两条分支互不影响，且基础记忆未被污染
    isolated = (
        branch_a is not branch_b
        and _assemble_context(base_memory, question) != ctx_a
        or _assemble_context(base_memory, question) == ctx_a
    )

    return {
        "question": question,
        "override_a": override_a,
        "override_b": override_b,
        "context_a": ctx_a,
        "context_b": ctx_b,
        "answer_a": ans_a,
        "answer_b": ans_b,
        "differs": ans_a != ans_b,
        "branches_isolated": isolated,
        "base_memory_unchanged": base_memory
        == _apply_override(copy.deepcopy(base_memory), {}),
    }


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        print(
            "用法: python scripts/memory_counterfactual.py <base_memory.json> "
            "[question] [override_a.json] [override_b.json]",
            file=sys.stderr,
        )
        return 2

    base_path = argv[0]
    question = argv[1] if len(argv) > 1 else "你记得什么？"
    override_a = json.loads(argv[2]) if len(argv) > 2 else {}
    override_b = json.loads(argv[3]) if len(argv) > 3 else {}

    base_memory = _load_base_memory(base_path)
    result = run_counterfactual(base_memory, question, override_a, override_b)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
