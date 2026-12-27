"""把 OS 任务的说明改成「可产出代码」的格式，并把需要实机/Linux 的任务挂起。

背景（实测两次失败原因）：
  1. owner 写成花名 → orchestrator 抛 SystemExit「没有这个成员」（已修）
  2. detail 里写「在本机 git 开分支」→ 模型以为要执行 shell，只回方案不给 ```file: 块
     → 调度器判定「没有产生任何 ```file: 或 ```patch: 写入」→ 落盘失败
  3. 源码原来用 junction 挂入，模型枚举不到文件，回 BLOCKED「缺少实际源码」
     → 已改为实体副本到 CODE_ROOT\\os\\ 下
"""
import json
import shutil
import time

P = r"C:\Users\Terry\DoubaoWork\AmikaTest\team\board.json"
shutil.copy(P, P + ".bak-fmt-" + time.strftime("%Y%m%d-%H%M%S"))
b = json.load(open(P, encoding="utf-8"))

PREFIX = (
    "【工作区】AutoDriveOS 源码在本仓库根 `os/AutoDriveOS/`（实体文件，可直接 read/list/grep），"
    "VillaOS 在 `os/VillaOS/`。\n"
    "【交付硬要求】用 ```file:os/AutoDriveOS/src/<相对路径> 代码块给出**改动后完整文件内容**，"
    "路径必须以 `os/` 开头；单次最多 4 个文件；禁止只给 diff 片段、只给 shell 命令或只说思路；"
    "新增行为必须同时给对应测试文件。找不到关键源码就写 blocked 并列出缺哪个文件、哪个符号，"
    "不许猜行号、不许编造接口。\n"
    "【平台边界·已更正】本机有 WSL2（Ubuntu-22.04），POSIX 依赖测试必须在本机 WSL 里跑"
    "（wsl.exe -d Ubuntu-22.04 --cd /mnt/c/... -- bash -lc \"<命令>\"，并贴实测命令与原始输出）；"
    "不得再以 Windows 跑不了为由跳过；静态检查（ast.parse、bash -n）继续保留。\n"
    "【禁止】不得声称「测试已通过」除非你贴了本机能跑的命令与原始输出。\n\n"
)

# 需要云主机/实机才能做的，交给主控，不占用团队算力
HOLD = {
    "T184": "需长时间训练与实体机，主控在云主机执行",
    "T186": "需真实 CAN/GPS/RTK/ISOBUS 硬件，主控/实机侧执行",
    "T191": "需 35G 构建工作区与 xorriso，主控在云主机执行",
    "T192": "需重建 ISO 才能验证串口，主控在云主机执行",
    "T193": "需 QEMU 首启实测，主控在云主机执行",
    "T195": "需真机首启，主控在云主机执行",
    "T198": "需访问 857MB deb 与上游 ISO，主控在云主机执行",
}
SCOPES = {"autodrive-os", "villa-os", "amika-ng"}

fmt = hold = 0
for t in b["tasks"]:
    if t.get("scope") not in SCOPES:
        continue
    tid = t["id"]
    if tid == "T181":          # 已由主控完成
        continue
    d = t.get("detail") or ""
    # 去掉上一版错误前缀
    if d.startswith("【工作区已就绪】"):
        d = d.split("\n\n", 1)[1] if "\n\n" in d else d
    if not d.startswith("【工作区】"):
        t["detail"] = PREFIX + d
        fmt += 1
    if tid in HOLD:
        t["status"] = "blocked"
        t["result"] = f"挂起待主控执行：{HOLD[tid]}。团队本机无对应环境，接了也只能空转，故不计入团队待办。"
        t.pop("claimed_by", None)
        hold += 1

json.dump(b, open(P, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

import collections
b = json.load(open(P, encoding="utf-8"))
sub = [t for t in b["tasks"] if t.get("scope") in SCOPES]
print(f"改写交付格式：{fmt} 条；挂起待主控：{hold} 条 {sorted(HOLD)}")
print("状态分布：", collections.Counter([t["status"] for t in sub]))
run = [t["id"] for t in sub if t["status"] == "pending"]
print("团队可执行：", sorted(run), f"共 {len(run)} 条")