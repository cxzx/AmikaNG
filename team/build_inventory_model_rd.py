"""盘点仓库里与大模型研发相关的入口，供插件层选择要包哪些。"""

import re
from pathlib import Path

repo = Path(r"C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG")
print("== amika_ng 顶层包 ==")
for d in sorted((repo / "amika_ng").iterdir()):
    if d.is_dir() and d.name not in {"__pycache__"}:
        n = len(list(d.glob("*.py")))
        print(f"  {d.name}/  ({n} py)")

print("\n== 命中 train/eval/quant/distill/token/bench 的模块 ==")
pat = re.compile(r"(train|eval|quant|distill|token|bench|corpus|deploy)", re.I)
for p in sorted((repo / "amika_ng").rglob("*.py")):
    if pat.search(p.name):
        print("  ", p.relative_to(repo).as_posix(), p.stat().st_size)

print("\n== scripts 下的模型相关脚本 ==")
for p in sorted((repo / "scripts").glob("*.py")):
    if pat.search(p.name):
        print("  ", p.name, p.stat().st_size)