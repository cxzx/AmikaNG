# VL-03 首启五条验收口径（v3）

复现命令：

    python scripts/vl03_firstboot_acceptance.py --host root@<宿主机IP> --json

| 编号 | 验收项 | 判据 |
|---|---|---|
| A1 | 内核版本 | `uname -r` == `7.0.14-30-pve` |
| A2 | 网络 | `ip -4 addr show vmbr0` 输出含 `inet` |
| A3 | 服务 | `pve-cluster`/`pveproxy`/`pvestatd` 三个均 `systemctl is-active` = active |
| A4 | 步骤标记 | `/var/lib/villa/steps/base.done` 存在（`test -f`） |
| A5 | 就绪探测 | `curl -ks https://127.0.0.1:8006` HTTP 状态码 = 200 |

单测（不依赖真实宿主机）：

    C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_vl03_acceptance.py -q

每条结果均记录原始命令输出作为证据；退出码 0 = 五条全过。待核实：宿主机 IP 与 ssh 凭据位置由运维提供后回填本页。
