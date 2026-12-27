# -*- coding: utf-8 -*-
"""看板「假 done」检测：任务标 done，但结果里点名的文件在仓库里不存在 —— 逐个列出来。

用法：
    python verify_done.py            # 只报告
    python verify_done.py --fix      # 把有问题的 done 任务改回 pending
"""
import json
import os
import re
import sys

TEAM = os.path.dirname(os.path.abspath(__file__))
CODE_ROOT = r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG"
BOARD = os.path.join(TEAM, "board.json")

# 只认形如 a/b/c.py 的仓库相对路径，避免误抓 "train.py" 这种裸文件名
PATH_RE = re.compile(r"((?:amika_ng|experiments|scripts|tests|docs|team|os)/[\w./\-]+\.(?:py|md|json|yaml|yml|txt))")


def _exists(rel: str) -> bool:
    """team/ 前缀的路径实际落在 AmikaTest/team，其余落在代码仓。"""
    if rel.startswith("team/"):
        if os.path.exists(os.path.join(TEAM, rel[len("team/"):])):
            return True
    return os.path.exists(os.path.join(CODE_ROOT, rel))


def main() -> int:
    fix = "--fix" in sys.argv
    b = json.load(open(BOARD, encoding="utf-8"))
    tasks = b["tasks"] if isinstance(b, dict) else b
    items = tasks if isinstance(tasks, list) else list(tasks.values())

    bad = []
    for t in items:
        if t.get("status") != "done":
            continue
        blob = (t.get("title") or "") + "\n" + (t.get("result") or "") + "\n" + (t.get("detail") or "")
        paths = sorted(set(PATH_RE.findall(blob)))
        # 模板占位符（如 amika_ng/具体文件.py）不算真实声明
        paths = [p for p in paths if not re.search(r"[\u4e00-\u9fff]", p)]
        if not paths:
            continue
        missing = [p for p in paths if not _exists(p)]
        if missing:
            bad.append((t.get("id"), t.get("owner"), missing))

    print(f"检查完成态任务中含文件点名的条目：发现 {len(bad)} 条声称产出但文件不存在")
    for tid, owner, missing in bad:
        print(f"  {tid:6s} {str(owner):10s} 缺: {', '.join(missing)}")

    if fix and bad:
        for t in items:
            if t.get("id") in {x[0] for x in bad}:
                t["status"] = "pending"
                t["result"] = f"[verify_done] 原结果声称的文件不存在，已退回待办：{t.get('result','')[:300]}"
        json.dump(b, open(BOARD, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        print(f"已把 {len(bad)} 条退回 pending")

    return 0 if not bad else 1


if __name__ == "__main__":
    sys.exit(main())