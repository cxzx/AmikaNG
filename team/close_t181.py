import json, shutil, time, os

p = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(p, p + ".bak-t181-" + time.strftime("%Y%m%d-%H%M%S"))
b = json.load(open(p, encoding="utf-8"))
ts = b["tasks"] if isinstance(b, dict) and "tasks" in b else b

RESULT = (
    "主控直做（vm 侧），提交 6a02920 + 文档 6df589d。"
    "改动：CORE_FOCUS_EDITIONS 由 (automotive,robotics) 扩为 "
    "(automotive,marine,agriculture,robotics)；EDITIONS[marine] 与 EDITIONS[agriculture] 的 core_focus 置 True；"
    "os-release 的 AUTODRIVE_CORE_FOCUS 改为按 CORE_FOCUS_EDITIONS 动态生成（原为硬编码 automotive,robotics）；"
    "test_adinstall.py 断言同步，测试改名 test_core_focus_is_four_domains。"
    "实测：os 域 218 项 OK(skipped=3)；全量 539 项 = 521 通过 + 3 失败 + 15 跳过，与改动前基线逐项一致。"
    "墨岩只需复核，不需重做。"
)

hit = 0
for t in ts:
    if str(t.get("id")) == "T181":
        t["status"] = "done"
        t["result"] = RESULT
        hit += 1
json.dump(b, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("T181 ->", "done" if hit else "NOT FOUND")

# 复核
b2 = json.load(open(p, encoding="utf-8"))
ts2 = b2["tasks"] if isinstance(b2, dict) and "tasks" in b2 else b2
import collections
print("villa-os:", collections.Counter([x.get("status") for x in ts2 if x.get("scope") == "villa-os"]))
print("autodrive-os:", collections.Counter([x.get("status") for x in ts2 if x.get("scope") == "autodrive-os"]))