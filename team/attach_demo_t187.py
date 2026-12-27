"""第 6 坑修复验证：让团队真的看到本机源码（attach 目录）。

根因（T178/T194/T190 的原始输出已证实）：
  团队成员跑在远端沙箱，工作目录 /mnt/data，
  它调 read 工具得到 "Path filter had no matches." —— 本机 os/ 目录它根本看不见。
  之前所有「缺少源码」的 blocked 都不是模型偷懒，是它真的没有文件。

修法：task_brief 的 attach 支持目录，把源码按文件拼进简报（已改 task_text）。
本脚本对 T187 做一次 code 模式示范：attach 上 AutoDriveOS 的 tests 目录，
看模型拿到真实源码后会不会产出 ```file: 块。
"""
import json
import shutil
import time
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
SRC = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\os-src\AutoDriveOS\src")
P = TEAM / "board.json"
shutil.copy(P, P.with_suffix(".json.bak-attach-" + time.strftime("%Y%m%d-%H%M%S")))

b = json.load(open(P, encoding="utf-8"))
t = [x for x in b["tasks"] if x["id"] == "T187"][0]
t["mode"] = "code"
t["status"] = "pending"
t["result"] = ""
t["attach"] = str(SRC / "bridge")
t["detail"] = (
    "【工作区说明】你现在能直接看到 AutoDriveOS 的真实源码清单（见下方「本机真实清单」），"
    "不需要再调工具找文件；找不到的内容才标「待核实」。\n"
    "【任务】建立测试替身账本 REALITY.md：把测试里用 fake/mock/stub 顶替真实硬件或真实模型的地方列成表，"
    "字段为：文件、测试方法、替身对象、替身替代了什么真实依赖、上线前必须真机验证什么。\n"
    "【交付】用 ```file:os/AutoDriveOS/REALITY.md 给出完整文件内容（Markdown 表格）。"
    "只写你在清单里真实看到的文件与方法，禁止编造。"
)
json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

# 先确认简报里真的有源码
import sys
sys.path.insert(0, str(TEAM))
import orchestrator as O
br = O.task_brief(t)
print("简报长度:", len(br))
print("含真实文件名:", "test_" in br)
print("含 def test_:", "def test_" in br)
print("--- 片段 ---")
i = br.find("本机真实清单")
print(br[i:i + 400] if i > 0 else br[:400])
