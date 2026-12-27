# -*- coding: utf-8 -*-
"""两处收尾：写盘被拒不该判死整条任务；代码轮超时要给够。"""
from pathlib import Path

p = Path(__file__).resolve().parent / "orchestrator.py"
s = p.read_text(encoding="utf-8")
n = 0

old_t = "CODE_TIMEOUT = 110"
if old_t in s:
    s = s.replace(old_t, "CODE_TIMEOUT = 260", 1)
    n += 1

# 关键：write_files 的 ValueError/RuntimeError 之前直接冒泡到任务层，
# 于是"想写 README.md 被拒""补丁语法错"这类**可自愈**的问题被当成任务失败（T223/T128 都死在这）。
# 现在改成把原因回贴给成员、本轮继续，它改到合法路径就能落盘。
old_w = "        changed.extend(write_files(text, repo, backups, created))"
new_w = '''        try:
            changed.extend(write_files(text, repo, backups, created))
        except (RuntimeError, ValueError) as exc:
            problems = [str(exc)]
            journal("write_rejected", task=t["id"], rounds=rounds, err=str(exc)[:200])
            prompt = (f"落盘被拒（调度器真实原因）：{exc}\\n\\n"
                      "这不是让你停下，而是让你换个写法：按上面这句话改文件路径或修语法，"
                      "然后重新给 ```file: 或 ```patch: 围栏。仓库里其它已允许的目录照常可写。")
            continue'''
if old_w in s:
    s = s.replace(old_w, new_w, 1)
    n += 1

p.write_text(s, encoding="utf-8")
print("patched", n, "of 2")