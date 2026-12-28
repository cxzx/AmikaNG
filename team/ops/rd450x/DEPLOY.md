# RD450X 站外宿主 · 第 1 段部署清单（只跑轻活）

> 结论先写死：这台机器的作用是「把 7×24 从笔记本身上卸下来」，不是提速。
> 第 1 段只跑轻活（文献检索、数据整理、批量脚本、watch 类守护），主团队继续留在笔记本；
> 观察 3 天不抖，再谈整体迁移（用 T505 的 cloud_bundle）。
> 任何一步不通就停在这，不回滚、不硬搬。

## 0. 网络前提（移动 1000M 家宽）

- **下行 1000M 对这件事没用**。团队编排是 API 等待型，真正吃的是**上行**和「跨境链路稳不稳」。
- 中国移动家宽基本 **没有公网 IPv4（CGNAT）**，做端口映射也不会通；别试，也别把 SSH 暴露到公网。
- 可能有公网 IPv6，但俄中 IPv6 互通质量差，**必须实测**，不能假设。
- 家宽晚高峰（20:00–23:00 CST）跨境抖动明显，这是设计时要留余量的原因。

### 三选一的穿透方式

| 方式 | 适用 | 代价 | 备注 |
|---|---|---|---|
| **Tailscale**（推荐先试） | 无公网 IP 也能连 | 打洞失败时走 DERP 中转，延迟可能 300ms+ | 免费额度够；`tailscale up` 后记下 100.x 地址 |
| 自建中转（香港 VPS + frp / tailscale DERP） | 想稳、想低延迟 | 一台 VPS 的钱（几十元/月） | 喀山→香港约 100–120ms，比 DERP 稳 |
| Cloudflare Tunnel | 只暴露 HTTP/网页面板 | 免费 | 长连 SSH 体验一般，别指望跑脚本交互 |

**先 Tailscale，实测不行再上香港中转**，不要一开始就搭复杂方案。

### 必须实测的四个数（在家里的机器上跑）

```bash
# 1) 上行带宽（移动 1000M 通常上行 30–50M，视套餐）
curl -s -o /dev/null -w 'upload=%{speed_upload} B/s\n' -F 'file=@/tmp/test.bin' https://speed.cloudflare.com/__up

# 2) 到公网的基础时延与丢包（从服务器往外，别从外面往里）
ping -c 20 223.5.5.5
mtr -rw -c 30 223.5.5.5        # 看丢包与抖动

# 3) 反向：在喀山的笔记本上对服务器（含 Tailscale 地址）做 30 次采样
#    ping <server-ip> / mtr -rw -c 30 <server-ip>

# 4) 端到端耗时：服务器起个临时服务，笔记本 curl 量总时间
#    服务器:  python3 -m http.server 8000
#    笔记本:  curl -o /dev/null -w 'total=%{time_total}s\n' http://<server-ip>:8000/
```

判定口径（用来决定要不要继续）：
- 端到端 RTT ≤ 250ms、丢包 < 1% → 可以继续；
- RTT 250–400ms 或偶发丢包 → 只能跑批处理/守护，别拿它做远程桌面；
- RTT > 400ms 或丢包 ≥ 3% → 停，改自建香港中转再测。

## 1. 系统

- Ubuntu Server 24.04 LTS，最小安装（不装桌面），SSH 开，内网固定 IP（路由器里做 DHCP 保留）。
- 时区 `Asia/Shanghai`，但**团队脚本一律用显式时区**（现有代码按 Europe/Moscow 跑日会，别被机器时区带偏）。
- 装完先 `apt update && apt upgrade -y`，装 `python3-venv git rsync tmux htop mtr-tiny ufw`。

## 2. 穿透

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --ssh          # 用同一账号登录，记下 100.x.y.z
sudo ufw allow in on tailscale0  # 只在 tailnet 内可达
```

## 3. 铺团队目录（只铺运行必需，不搬历史产出）

```bash
rsync -av --partial \
  --exclude 'logs/*' --exclude 'data/papers' --exclude 'skills/*/node_modules' \
  --exclude 'runtime/amika_cp/data/deepseek-profile' \
  /path/to/AmikaTest/team/  ~/AmikaTest/team/
```

（等 T505 的 `cloud_bundle.tar.gz` 出来就直接用那个包，别手工挑文件。）

## 4. 第 1 段只做这些（不进主链路）

- `python3 -m venv .venv && .venv/bin/pip install -r requirements.txt`（缺依赖按实际报错补）
- 自检：`.venv/bin/python proactive.py status`、`.venv/bin/python channel_health.py tail --interval 600`（只读，不派活）
- 轻活入口：文献检索、数据整理、批量脚本；**不启动 orchestrator loop、不接 DeepSeek 无头浏览器、不碰 Copilot**
- systemd 单元示例（跑起来后按需加）：

```ini
[Unit]
Description=Amika light watcher
After=network-online.target
[Service]
WorkingDirectory=/home/terry/AmikaTest/team
ExecStart=/home/terry/AmikaTest/team/.venv/bin/python channel_health.py tail --interval 600
Restart=always
RestartSec=30
[Install]
WantedBy=multi-user.target
```

## 5. 安全

- 只开 Tailscale 网段访问，公网不映射任何端口。
- SSH 关密码登录，只留密钥；`PermitRootLogin no`。
- 家里路由器别开 DMZ。

## 6. 回滚

任何一步实测不达标 → 停在第 1 段，团队留在笔记本，不产生任何"半迁移"状态。

## 7. 人工环节（只能老板做）

搬到服务器时 **DeepSeek 网页版 / Copilot 的登录态带不过去**，要在服务器上重新走一遍浏览器授权（`copilot login` / `copilot finish`）。
所以切换窗口必须挑老板在电脑前的时候，脚本先把流程铺好，到扫码那一步再喊人。

## 8. 待老板确认的四项

1. CPU 型号（E5-26xx v3 / v4）、内存条数、有没有 SSD/RAID 卡
2. 放哪个房间、家里人能否接受 2U 风扇 24 小时噪音
3. 家里上行带宽实测值（上面的命令 1）
4. 有没有 IMM/独立管理口（国外出问题时唯一的救命通道）