import json, shutil, time

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(P, P + ".bak-envnote-" + time.strftime("%Y%m%d-%H%M%S"))
b = json.load(open(P, encoding="utf-8"))
ts = b["tasks"] if isinstance(b, dict) and "tasks" in b else b

PREFIX = (
    "【工作区已就绪】源码同步到本机 C:\\Users\\Terry\\DoubaoWork\\AmikaTest\\os-src\\"
    "（AutoDriveOS / VillaOS 各自含 .git，tag v0.1-merged，HEAD 6df589d）。"
    "【平台边界·已更正】本机有 WSL2（Ubuntu-22.04，已实测可用）。旧“Windows 跑不了 POSIX 测试”的口径作废："
    "POSIX 依赖测试必须在本机 WSL 里跑（wsl.exe -d Ubuntu-22.04 --cd /mnt/c/... -- bash -lc \"<命令>\"），并贴实测命令与输出；"
    "本机可直接完成读码、改码、写文档、单测与 make test 全量等 Linux 侧测试；仅缺真实硬件（如串口/实体机）时再注明需真机或云主机。"
    "【交付方式】在本机 git 开分支（名形如 work/<任务号>），改完把分支名 + git diff --stat + 自测输出写进 result；"
    "主控负责打包回云主机跑 Linux 侧验收后再合主干，不要直接改主干。"
    "【质量门（白露守）】任何数字必须贴命令与原始输出；冷启>3s、首 token>800ms、内存>2GB 不标完成，只标「已达部分+差距」；"
    "对外文案出现「自动驾驶系统/无人驾驶/L2+」直接打回。\n\n"
)

hit = 0
for t in ts:
    tid = str(t.get("id"))
    if tid.startswith("T") and tid[1:].isdigit() and 182 <= int(tid[1:]) <= 201:
        d = t.get("detail") or ""
        if "【工作区已就绪】" not in d:
            t["detail"] = PREFIX + d
            hit += 1

json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("已补环境说明的任务数:", hit)

b2 = json.load(open(P, encoding="utf-8"))
ts2 = b2["tasks"] if isinstance(b2, dict) and "tasks" in b2 else b2
import collections
for sc in ("autodrive-os", "villa-os", "amika-ng"):
    sub = [x for x in ts2 if x.get("scope") == sc]
    print(sc, collections.Counter([x.get("status") for x in sub]))
print("示例 T182 前 120 字:", [x for x in ts2 if x.get("id") == "T182"][0]["detail"][:120])