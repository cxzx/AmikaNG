"""编程能力微评测（clean-room 自研，纯标准库）。

面向东方青龙（龙女）的编程成长闭环：固定 Python 小题、提取回答中的代码、
在受限子进程里运行单元测试，输出 pass@1 / 语法通过率 / 执行通过率，并可
把 ``coding`` 能力分写入成长账本。思想来自公开代码评测实践（函数级单测 +
沙箱执行），不复制第三方题库或源码。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from typing import Any, Iterable, Optional

# 固定微评测集：题目自写，覆盖算术、条件、列表、字符串、递归、边界值。
MICRO_TASKS: list[dict[str, Any]] = [
    {
        "id": "add",
        "category": "arithmetic",
        "prompt": "写一个 Python 函数 add(a, b)，返回 a 与 b 的和。只输出代码。",
        "test": "assert add(2, 3) == 5\nassert add(-1, 1) == 0\nassert add(0, 0) == 0\n",
    },
    {
        "id": "is_even",
        "category": "condition",
        "prompt": "写一个 Python 函数 is_even(n)，n 为偶数返回 True，否则返回 False。只输出代码。",
        "test": "assert is_even(2) is True\nassert is_even(3) is False\nassert is_even(0) is True\n",
    },
    {
        "id": "maximum",
        "category": "condition",
        "prompt": "写一个 Python 函数 maximum(a, b)，返回两个数中较大的那个。只输出代码。",
        "test": "assert maximum(3, 5) == 5\nassert maximum(-2, -7) == -2\nassert maximum(4, 4) == 4\n",
    },
    {
        "id": "reverse_text",
        "category": "string",
        "prompt": "写一个 Python 函数 reverse_text(s)，返回反转后的字符串。只输出代码。",
        "test": "assert reverse_text('abc') == 'cba'\nassert reverse_text('') == ''\nassert reverse_text('龙女') == '女龙'\n",
    },
    {
        "id": "sum_list",
        "category": "list",
        "prompt": "写一个 Python 函数 sum_list(nums)，返回列表 nums 中所有数字之和，空列表返回 0。只输出代码。",
        "test": "assert sum_list([1, 2, 3]) == 6\nassert sum_list([]) == 0\nassert sum_list([-2, 5]) == 3\n",
    },
    {
        "id": "factorial",
        "category": "recursion",
        "prompt": "写一个 Python 函数 factorial(n)，返回 n 的阶乘，0 的阶乘为 1。只输出代码。",
        "test": "assert factorial(0) == 1\nassert factorial(1) == 1\nassert factorial(5) == 120\n",
    },
    {
        "id": "is_palindrome",
        "category": "string",
        "prompt": "写一个 Python 函数 is_palindrome(s)，判断字符串 s 是否为回文，返回布尔值。只输出代码。",
        "test": "assert is_palindrome('aba') is True\nassert is_palindrome('abc') is False\nassert is_palindrome('') is True\n",
    },
    {
        "id": "count_vowels",
        "category": "string",
        "prompt": "写一个 Python 函数 count_vowels(s)，统计字符串 s 中英文字母 aeiou（不区分大小写）的出现次数。只输出代码。",
        "test": "assert count_vowels('hello') == 2\nassert count_vowels('AEIOU') == 5\nassert count_vowels('xyz') == 0\n",
    },
    {
        "id": "unique_list",
        "category": "list",
        "prompt": "写一个 Python 函数 unique_list(nums)，按首次出现顺序返回去重后的列表。只输出代码。",
        "test": "assert unique_list([1, 2, 1, 3, 2]) == [1, 2, 3]\nassert unique_list([]) == []\nassert unique_list([5, 5]) == [5]\n",
    },
    {
        "id": "gcd",
        "category": "math",
        "prompt": "写一个 Python 函数 gcd(a, b)，返回两个正整数的最大公约数。只输出代码。",
        "test": "assert gcd(12, 18) == 6\nassert gcd(7, 13) == 1\nassert gcd(9, 9) == 9\n",
    },
]

_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.S | re.I)


def extract_code(response: Any) -> str:
    """从模型回答提取 Python 代码：优先 fenced block，否则取原文。"""
    text = str(response or "").strip()
    if not text:
        return ""
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1).strip()
    else:
        # 去掉可能的前缀说明，从第一个 def/class/import 行开始。
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if re.match(r"^\s*(def|class|import|from)\b", line):
                text = "\n".join(lines[i:]).strip()
                break
    return text


def _run_harness(code: str, tests: str, timeout: float = 3.0) -> dict[str, Any]:
    """在独立子进程里执行代码与单测；返回阶段化结果，避免单条失败拖垮评测。"""
    harness = (
        "import json, sys, traceback\n"
        "ns = {}\n"
        f"code = {code!r}\n"
        f"tests = {tests!r}\n"
        "try:\n"
        "    exec(compile(code, '<answer>', 'exec'), ns)\n"
        "except Exception:\n"
        "    print('RESULT:' + json.dumps({'passed': False, 'stage': 'definition', "
        "'error': traceback.format_exc(limit=2)}, ensure_ascii=False))\n"
        "    sys.exit(0)\n"
        "try:\n"
        "    exec(compile(tests, '<tests>', 'exec'), ns)\n"
        "except AssertionError:\n"
        "    print('RESULT:' + json.dumps({'passed': False, 'stage': 'tests', "
        "'error': 'assertion'}, ensure_ascii=False))\n"
        "    sys.exit(0)\n"
        "except Exception:\n"
        "    print('RESULT:' + json.dumps({'passed': False, 'stage': 'tests', "
        "'error': traceback.format_exc(limit=2)}, ensure_ascii=False))\n"
        "    sys.exit(0)\n"
        "print('RESULT:' + json.dumps({'passed': True, 'stage': 'tests', 'error': ''}, ensure_ascii=False))\n"
    )
    try:
        with tempfile.TemporaryDirectory(prefix="amika_code_eval_") as d:
            p = os.path.join(d, "case.py")
            with open(p, "w", encoding="utf-8") as f:
                f.write(harness)
            env = {"PATH": os.environ.get("PATH", ""), "PYTHONIOENCODING": "utf-8",
                   "PYTHONDONTWRITEBYTECODE": "1"}
            proc = subprocess.run(
                [sys.executable, "-I", p], cwd=d, env=env,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=timeout,
            )
            out = (proc.stdout or "") + (proc.stderr or "")
            for line in reversed(out.splitlines()):
                if line.startswith("RESULT:"):
                    return json.loads(line[len("RESULT:"):])
            return {"passed": False, "stage": "harness",
                    "error": out.strip()[-400:] or f"exit={proc.returncode}"}
    except subprocess.TimeoutExpired:
        return {"passed": False, "stage": "timeout", "error": f">{timeout}s"}
    except Exception as exc:
        return {"passed": False, "stage": "harness", "error": f"{type(exc).__name__}: {exc}"}


def evaluate_response(task: dict[str, Any], response: Any, *, timeout: float = 3.0) -> dict[str, Any]:
    """评测单题回答，返回 passed / syntax_ok / executed / stage / error / code。"""
    code = extract_code(response)
    if not code:
        return {"id": task.get("id"), "passed": False, "syntax_ok": False,
                "executed": False, "stage": "empty", "error": "空回答", "code": ""}
    try:
        compile(code, "<answer>", "exec")
        syntax_ok = True
    except SyntaxError as exc:
        syntax_ok = False
        return {"id": task.get("id"), "passed": False, "syntax_ok": False,
                "executed": False, "stage": "syntax", "error": str(exc), "code": code}
    res = _run_harness(code, str(task.get("test") or ""), timeout=timeout)
    return {
        "id": task.get("id"),
        "passed": bool(res.get("passed")),
        "syntax_ok": syntax_ok,
        "executed": res.get("stage") in ("tests", "timeout") and res.get("stage") != "definition",
        "stage": res.get("stage", "unknown"),
        "error": str(res.get("error") or "")[:400],
        "code": code,
    }


def summarize(records: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """汇总逐题评测：pass@1、语法通过率、执行通过率、分类通过率。"""
    rows = list(records or [])
    n = len(rows)
    passed = sum(1 for r in rows if r.get("passed"))
    syntax = sum(1 for r in rows if r.get("syntax_ok"))
    executed = sum(1 for r in rows if r.get("executed"))
    cats: dict[str, Counter] = {}
    for r in rows:
        c = str(r.get("category") or "unknown")
        cats.setdefault(c, Counter())
        cats[c]["n"] += 1
        cats[c]["passed"] += int(bool(r.get("passed")))
    by_category = {
        c: {"n": v["n"], "passed": v["passed"],
            "pass_rate": round(v["passed"] / v["n"], 4) if v["n"] else 0.0}
        for c, v in sorted(cats.items())
    }
    return {
        "ok": True,
        "n": n,
        "passed": passed,
        "pass_rate": round(passed / n, 4) if n else 0.0,
        "syntax_rate": round(syntax / n, 4) if n else 0.0,
        "execution_rate": round(executed / n, 4) if n else 0.0,
        "by_category": by_category,
        "records": rows,
        "note": "pass@1 在固定微评测集上统计；合成小题不能替代真实仓库级编码评测。",
    }


def evaluate_predictions(tasks: Iterable[dict[str, Any]] = MICRO_TASKS,
                         predictions: Optional[dict[str, str] | list[str]] = None,
                         *, timeout: float = 3.0) -> dict[str, Any]:
    """按 tasks 顺序评测 predictions（dict[id]->response 或与 tasks 对齐的列表）。"""
    task_list = list(tasks or MICRO_TASKS)
    if predictions is None:
        predictions = {}
    if isinstance(predictions, dict):
        pred_iter = [predictions.get(t.get("id"), "") for t in task_list]
    else:
        pred_iter = list(predictions)
        if len(pred_iter) < len(task_list):
            pred_iter += [""] * (len(task_list) - len(pred_iter))
    rows = []
    for task, pred in zip(task_list, pred_iter):
        rec = evaluate_response(task, pred, timeout=timeout)
        rec["category"] = task.get("category")
        rec["prompt"] = task.get("prompt")
        rec["response"] = str(pred or "")
        rows.append(rec)
    return summarize(rows)


def record_coding_growth(result: dict[str, Any], store_dir: Optional[str] = None,
                         notes: str = "") -> dict[str, Any]:
    """把微评测 pass_rate 作为 coding 能力分写入成长账本。"""
    from .growth import GrowthLedger
    ledger = GrowthLedger(store_dir)
    metrics = {"coding": float(result.get("pass_rate") or 0.0)}
    msg = notes or f"source=coding_eval; n={result.get('n')}; passed={result.get('passed')}"
    return ledger.record(metrics, notes=msg)


__all__ = ["MICRO_TASKS", "extract_code", "evaluate_response", "evaluate_predictions",
           "summarize", "record_coding_growth"]
