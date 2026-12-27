# -*- coding: utf-8 -*-
"""兜底链错开：断线时不至于 12 个人退化成同一个模型。

现状问题（用户看图就察觉了）：
  12 个成员的 model_fallbacks[0] 几乎全是 deepseek-v4-pro，
  所以面板每张卡下面都挂着 deepseek 标签；真断线时全队会同时落到同一个模型，
  12 份人格变成 1 个模型的 12 次复读，多样性归零。

原则：
  1. 主模型不动（多样性本来就有 6 家）；
  2. 第一兜底尽量分散到不同厂商；
  3. 保证任何单一通道挂掉，团队仍剩 ≥3 个不同模型在跑。
"""
import json
import shutil
from datetime import datetime
from pathlib import Path

P = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\roster.json")
shutil.copy(P, P.with_suffix(".json.bak-fb-" + datetime.now().strftime("%Y%m%d-%H%M%S")))
r = json.load(open(P, encoding="utf-8"))

NEW = {
    "moyan":    ["gpt-6.2-sol", "deepseek-v4-pro", "glm-5.3"],
    "qinglan":  ["glm-5.3", "deepseek-v4.1-flash-1214", "gpt-6.1-sol"],
    "songjian": ["deepseek-v4-pro", "glm-5.3", "gpt-6.2-sol"],
    "yunchi":   ["claude-sonnet-5.5", "deepseek-v4-pro", "glm-5.3"],
    "bailu":    ["claude-sonnet-5.5", "glm-5.3", "deepseek-v4.1-flash-1214"],
    "changeng": ["deepseek-v4-pro", "claude-sonnet-5.5", "glm-5.3"],
    "yanzhou":  ["gpt-6.2-sol", "claude-sonnet-5.5", "deepseek-v4-pro"],
    "xuanpu":   ["claude-sonnet-5.5", "glm-5.3", "gpt-6.2-sol"],
    "tingyun":  ["claude-sonnet-5.5", "deepseek-v4-pro", "gpt-6.1-sol"],
    "zhiwei":   ["deepseek-v4-pro", "gpt-6.2-sol", "glm-5.3-flash"],
    "shouzhuo": ["deepseek-v4.1-flash-1214", "glm-5.3", "claude-sonnet-5.5"],
    "zhiheng":  ["gpt-6.2-sol", "deepseek-v4-pro", "claude-sonnet-5.5"],
}

for m in r["members"]:
    if m["id"] in NEW:
        m["model_fallbacks"] = NEW[m["id"]]

json.dump(r, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

import collections
first = collections.Counter(m["model_fallbacks"][0] for m in r["members"])
print("改后第一兜底分布：")
for k, v in first.most_common():
    print(f"  {k:<26} {v} 人")
print()
for m in r["members"]:
    print(f"{m['name']:<4} 主={m['model']:<22} → {', '.join(m['model_fallbacks'])}")