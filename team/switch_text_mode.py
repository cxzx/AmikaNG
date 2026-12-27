"""第三次策略调整：OS 任务统一改为 text 模式。

原因（三轮实测）：
  code 模式下 run_code_agent 要求模型输出 ```file: 整文件块，
  而 claude-sonnet-5.5 在拿到片段后仍以「缺少完整方法体」为由拒绝产出，
  r1/r2/r3 三轮全部 BLOCKED，属于模型自身保守，不是缺材料。
  强行要求 file 块只会空转烧 token。

改为 text 模式：
  团队产出「定位 + 改法 + 验收命令 + 风险」的方案，主控据此落地代码并在云主机跑 Linux 验收。
  这和 REVIEW §7 的分工一致（本机证明想对了，云主机证明跑通了）。
"""
import json
import shutil
import time

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(P, P + ".bak-textmode-" + time.strftime("%Y%m%d-%H%M%S"))
b = json.load(open(P, encoding="utf-8"))

TAIL = (
    "\n\n【交付形态（本轮）】不要再贴整文件代码，也不要因为「看不到完整文件」而 blocked。"
    "产出这四段即可：\n"
    "1) 定位：要改哪个文件的哪个函数/哪几行，为什么错；\n"
    "2) 改法：给出精确的 before→after 代码片段（几行即可）；\n"
    "3) 验收：在 Linux 云主机上要跑的命令与期望输出；\n"
    "4) 风险：这次改动可能影响哪些用例。\n"
    "材料不足就明确写「需要主控提供 X 文件的 Y 函数」，不要空转三轮。"
)
SCOPES = {"autodrive-os", "villa-os", "amika-ng"}

n = 0
for t in b["tasks"]:
    if t.get("scope") not in SCOPES:
        continue
    if t["id"] == "T181":      # 已由主控完成
        continue
    if t["status"] == "blocked" and "挂起待主控执行" in str(t.get("result") or ""):
        continue               # 需实机的保持挂起
    t["mode"] = "text"
    d = t.get("detail") or ""
    if "【交付形态（本轮）】" not in d:
        t["detail"] = d + TAIL
    if t["id"] == "T182":
        continue               # 已由主控做完，稍后单独结单
    if t["status"] in ("blocked",):
        t["status"] = "pending"
        t["result"] = ""
    n += 1

json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

import collections
b = json.load(open(P, encoding="utf-8"))
sub = [t for t in b["tasks"] if t.get("scope") in SCOPES]
print("改为 text 模式：", n, "条")
print("状态：", collections.Counter([t["status"] for t in sub]))
print("可跑：", sorted(t["id"] for t in sub if t["status"] == "pending"))