# -*- coding: utf-8 -*-
"""修三个把成员卡死的点：轮次太少、只读不写、路径被拒后不知道往哪写。"""
import re
from pathlib import Path

p = Path(__file__).resolve().parent / "orchestrator.py"
s = p.read_text(encoding="utf-8")
n = 0

# 1) 3 轮不够：成员普遍先读 4~6 个文件才动手，第 3 轮就超时判死。
old = "CODE_MAX_ROUNDS = 3"
new = "CODE_MAX_ROUNDS = 5"
if old in s:
    s = s.replace(old, new, 1)
    n += 1

# 2) 从第 2 轮起强制落盘：deepseek 在代码模式里会一轮接一轮地"再读一个文件"，
#    把 5 轮全用光也不给 file 围栏。这里把"必须动手"写死。
old2 = '''        prompt = ("工具返回（调度器执行的真实结果）：\\n" + obs +
                  "\\n\\n继续：要更多文件就用 [[read:]]/[[list:]]/[[grep:]]；改代码给 ```file: 整份文件；"
                  "改完可用 [[test:]] 自测；确认完成后给最终结论。")'''
new2 = '''        _must_write = rounds >= 2
        prompt = ("工具返回（调度器执行的真实结果）：\\n" + obs +
                  "\\n\\n继续：要更多文件就用 [[read:]]/[[list:]]/[[grep:]]；改代码给 ```file: 整份文件；"
                  "改完可用 [[test:]] 自测；确认完成后给最终结论。"
                  + ("\\n\\n【本轮硬要求】你已经读过文件了，**这一轮必须给出至少一个 ```file: 或 ```patch: 围栏**。"
                     "再只读不写，本轮判为失败，任务直接打回。宁可先落一版、下一轮再改，也不要继续读。"
                     if _must_write else ""))'''
if old2 in s:
    s = s.replace(old2, new2, 1)
    n += 1

# 3) 每轮最多读 2 个文件：一次读 6 个会把上下文吃满，写代码的位置就没了。
old3 = '''    obs: list[str] = []'''
new3 = '''    if len(reads) > 2:
        reads = reads[:2]
    obs: list[str] = []'''
if old3 in s:
    s = s.replace(old3, new3, 1)
    n += 1

# 4) 路径被拒时告诉它该写到哪，而不是只丢一句"拒绝"
old4 = '''        raise ValueError(f"只允许改 {ALLOW_DIRS} 下的文件，拒绝：{rel}")'''
new4 = '''        raise ValueError(
            f"只允许改 {ALLOW_DIRS} 下的文件，拒绝：{rel}。"
            f"请把这份内容写到允许目录下（例如 experiments/ 或 docs/ 或 amika_ng/ 内对应模块），"
            f"不要改仓库根目录的 README.md。")'''
if old4 in s:
    s = s.replace(old4, new4, 1)
    n += 1

p.write_text(s, encoding="utf-8")
print("patched", n, "of 4")