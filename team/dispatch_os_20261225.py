import json, subprocess, sys, os

T = r"C:\Users\Terry\DoubaoWork\AmikaTest\team"
ORCH = os.path.join(T, "orchestrator.py")

TASKS = [
    # ---------------- AutoDriveOS ----------------
    ("AD-01 四域并列：CORE_FOCUS_EDITIONS 扩到船/车/农机/人形", "墨岩", 1, "autodrive-os", "code",
     "改 os/adinstall.py:60 的 CORE_FOCUS_EDITIONS 为 ('automotive','marine','agriculture','robotics')；同步 os/test_adinstall.py 的 test_core_focus_* 断言。验收：cd AutoDriveOS/src && make test 退出码0，且 python3 -m os.adinstall plan --edition marine 输出 core_focus 里 marine 为 primary。这是用户第3次强调的四域口径冲突，优先级最高。"),
    ("AD-02 修 3 个失败测试（测试基线 521/539）", "白露", 1, "autodrive-os", "code",
     "失败项：bridge/test_auto_e2e_runner.py:25、bridge/test_e2e_adapter.py:288（断言 source_present，快照排除了 third_party/e2e 源码）；kernel/test_adipc_kernel.py:218（缺 os/out/arm64/autodrive-7.4-arm64.img.gz，同文件其他用例都 skip 独它没判）。改法：缺件走 skipUnless/skipTest，不要删断言。验收：cd AutoDriveOS/src && make test 退出码0，输出 SKIP 数从15升到18左右，FAIL 0。"),
    ("AD-03 AutoDriveOS 基线推送远端（本地 tag v0.1-merged 已建）", "长庚", 2, "autodrive-os", "code",
     "vm 上已 git init 并提交 bbdb68c、打 tag v0.1-merged（425 文件）。验收：在 GitHub 建仓库并把该 tag 推上去，git log --oneline 可查；.gitignore 已覆盖 out/ *.ko *.img *.iso 等大件。"),
    ("AD-04 人形行走攻坚（唯一进行中技术主线）", "玄圃", 1, "autodrive-os", "code",
     "现状：PPO 训练160k步仍1.8s跌倒；CPG 0.080m/s、抬脚1.4cm、210.1s漂移跌倒。目标：MuJoCo 内连续行走≥300s不跌倒、≥0.5m/s、抬脚≥5cm、可转向。先出30天阶段目标与训练曲线规范，每轮贴评测脚本原始输出。"),
    ("AD-05 旧架构叙事降级（文档口径）", "松间", 2, "autodrive-os", "text",
     "src/docs/architecture.md 仍写'Autoware为底座+ROS2 DDS'并把船/农机/人形放第8/9节当扩展，与四域并列冲突。加顶部弃用横幅指向根 ARCHITECTURE.md；docs/adros2-direct-kernel.md 标历史设计。验收：grep 该文件无'Autoware 为底座'作为现行结论的表述。"),
    ("AD-06 四域各自最小实体验证（船/车/农机/人形）", "青岚", 1, "autodrive-os", "code",
     "四域全是 hardware_verified=False，无一条真实传感器/执行器闭环。最小验收：车 CAN 收发一帧；船 NMEA 接一次实 GPS；农机 RTK 固定解+ISOBUS 农具响应；人形实体站立10s。每域贴原始日志，做不了的写 blocked 并说明缺什么硬件。"),
    ("AD-07 测试替身账本 REALITY.md", "白露", 2, "autodrive-os", "text",
     "69个测试文件中20个用 fake/mock/inject，存在 bridge/_tv_stub 假torchvision。新增 src/tests/REALITY.md 逐文件标 real/fake/skip；把 physical_hardware_verified=False(13处)、real_camera_verified=False(7处) 进 CI 输出。验收：文件存在且行数覆盖69项。"),
    ("AD-08 端到端实时性决策（数据已实测）", "玄圃", 2, "autodrive-os", "code",
     "实测 METEOR 16s/帧、METEOR2 9.6s/帧、AutoE2E 111s/帧，远低于实时。二选一：优化到≥10Hz，或明确降级为'离线规划辅助'并改文档与测试口径。验收：出决策文档+对应断言。"),
    ("AD-09 人工接管状态机 bridge/handover.py", "墨岩", 2, "autodrive-os", "code",
     "四域共用接管/释放/超时MRM。验收：单测覆盖超时与急停路径，make test 全绿。"),
    ("AD-10 AmikaNG 跨机分叉合并（0.43.0 未推送）", "长庚", 1, "amika-ng", "code",
     "vm AmikaNG-main HEAD 78b61f7=0.43.0 与 Windows C:\\Users\\Terry\\DoubaoWork\\chats\\2026-12-20\\new-chat\\AmikaNG HEAD 0a3cf86 分叉，origin/main 仍 f60ec29=0.42.0。验收：合成一条 main 并推送，git log --graph 无分叉，python3 -m amika_ng.cli doctor 仍通过。"),
    # ---------------- VillaOS ----------------
    ("VL-01 重建 v4 镜像（只换 villa-late.sh 一个文件）", "长庚", 1, "villa-os", "code",
     "v3 ISO 是12-18构建、打进去的是7203字节旧版 villa-late.sh；12-25 版9754字节含4项关键修复（unset DEBIAN_* 修 apt exit 100、/dev/pts 挂载检查、rm -f /etc/network/interfaces.new 修无IP根因、policy-rc.d 结束后必删）。用增量 -map 重建，分钟级。验收：新 ISO 与外置 SHA256 记录，REBUILD.md 更新。"),
    ("VL-02 首启加串口观测（GRUB console=ttyS0）", "长庚", 1, "villa-os", "code",
     "boot2/3/4-serial.log 三份等长2868字节，全部停在 Loading initial ramdisk，从未进用户态，因为没加串口控制台看不到后续。验收：内核行含 console=ttyS0,115200 ignore_loglevel，重建后串口日志能看到用户态输出。"),
    ("VL-03 首启五条验收（v3 从未通过）", "白露", 1, "villa-os", "code",
     "验收：uname -r=7.0.14-30-pve；ip -4 addr show vmbr0 有IP；systemctl is-active pve-cluster pveproxy pvestatd 全active；ls /var/lib/villa/steps/*.done 至少base；curl -k https://127.0.0.1:8006 返回200。五条全过才标完成，缺一条只标'已达部分+差距'。"),
    ("VL-04 Secure Boot prohibited 定性", "墨岩", 1, "villa-os", "code",
     "boot 日志有 'error: prohibited by secure boot policy.' 后停住。二选一：签名链走通（mokutil --sb-state 无 prohibited），或明确写'走回退路径'并在文档与日志标注。不许含糊。"),
    ("VL-09 AmikaNG 超模+龙女集成实机验证", "青岚", 1, "villa-os", "code",
     "代码已改（payload/villa-amika.sh、amika_pve.py、bootstrap step_amika），但从未在真机跑过一次首启。验收：首启到 amika.done；systemctl is-active amika-gateway=active；curl http://127.0.0.1:5800/ 有响应；/opt/amika/amika_ng 存在；amika-pve status 出真实JSON。"),
    ("VL-06 上游版本断言", "墨岩", 2, "villa-os", "code",
     "REBUILD.md 自己说换版本会改变 kernel 版本与包集合，但 preseed/grub/构建脚本都没校验。villa-late.sh 加断言：PVE 必须9.3.x、kernel 必须7.0.14-30-pve，不符则写状态文件并退出非0。"),
    ("VL-07 消除 bootstrap 双副本", "墨岩", 2, "villa-os", "code",
     "firstboot.sh 第17-484行内嵌了一份 villa-bootstrap.sh，与 payload/villa-bootstrap.sh 并存（本次已强制同步、diff为空，但结构上会再漂移）。改为首启 install /villa/villa-bootstrap.sh，删内嵌块；make check 断言一致性。"),
    ("VL-05 deb 本体归档 + 上游 ISO SHA256", "长庚", 2, "villa-os", "code",
     "payload/pve-repo 只有 Packages/Packages.gz（773包索引），857MB deb 本体未入包；两个上游 ISO（debian 3,964,551,168 / proxmox 1,808,074,752）无 SHA256 记录。验收：flat 目录 sha256 清单且条目数与773一致；两 ISO 校验值写进 external/MANIFEST.md。"),
    ("VL-10 龙女在 headless 服务器上的形态定案", "青岚", 2, "villa-os", "code",
     "butler-dragon 无 DISPLAY 直接拒绝，xvfb-run 路径只写在提示里没实测。二选一并写进文档：① xvfb-run -s '-screen 0 1280x800x24' 实测能起；② 明确'服务器不出形象，只出语音+接口'并同步提示语。"),
    ("VL-11 MCP 六工具联调", "停云", 2, "villa-os", "code",
     "pve_status/pve_vms/pve_storage/pve_tasks 各一次真实调用；ha_states/ha_call_service 需 HA 实例，没有就标 blocked 并写明缺什么。验收：调用原始输出贴出。"),
    ("VL-12 AmikaNG 源码打盘流程固化", "长庚", 2, "villa-os", "code",
     "REBUILD.md §2.5 的 amika-src.tar.zst 生成命令（三个 -map）要进构建脚本，不能只写在文档里。验收：ISO 内 /villa/amika-src.tar.zst 存在且 sha256 记录；同时测出实际体积（文档里写的'约2-4MB'是估算）。"),
]

ok, fail = [], []
for title, owner, prio, scope, mode, detail in TASKS:
    cmd = [sys.executable, ORCH, "add", title, "--owner", owner,
           "--priority", str(prio), "--scope", scope, "--mode", mode, "--detail", detail]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    line = (r.stdout or "").strip().replace("\n", " ")
    if r.returncode == 0:
        ok.append((title[:28], owner, line[-90:]))
    else:
        fail.append((title[:28], line[-120:], (r.stderr or "")[-200:]))

for a in ok:
    print("OK  ", a[0], "|", a[1], "|", a[2])
for a in fail:
    print("FAIL", a[0], "|", a[1], "|", a[2])
print(f"\n成功 {len(ok)} / 失败 {len(fail)}")