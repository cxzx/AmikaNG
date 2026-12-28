# RD450X · PVE 上跑团队（替代采购清单）

> 老板已确认：CPU / 内存 / 盘都有，**PVE 已装好**。
> 所以 `BOM.md` 里那套采购清单作废，不用买件了；本文替代它。
> 目标不变：把「团队 7×24」从笔记本卸到这台机器上，先跑轻活，稳了再切主链路。

## 一、形态：在 PVE 里用 LXC，不要直接用宿主机

| 方式 | 开销 | 快照/回滚 | 适合 |
|---|---|---|---|
| **LXC（推荐）** | 几乎为零，共享内核 | 有，秒级 | 纯 Python 的编排 + 守护，就是你要的 |
| KVM 虚拟机 | 多一层，但可忽略 | 有，更彻底 | 以后要跑无头浏览器、要独立内核时再用 |
| 直接装在 PVE 宿主机 | 零 | **没有** | 不推荐：一堆 pip 依赖铺在宿主上，升级 PVE 或回滚都难受 |

建容器（Ubuntu 24.04，2 vCPU / 4GB / 32GB 盘，unprivileged + nesting）：

```bash
pct create 201 local:vztmpl/ubuntu-24.04-standard_24.04-2_amd64.tar.zst \
  --hostname amika-team --cores 2 --memory 4096 --swap 1024 \
  --rootfs local-lvm:32 --unprivileged 1 \
  --features nesting=1 --net0 name=eth0,bridge=vmbr0,ip=dhcp --onboot 1
pct start 201 && pct enter 201
```

团队实际只吃 1.5GB、CPU 常年在 10% 以下，2C/4G 是给了三倍余量。

## 二、三个必踩的坑（先说，省得白折腾一晚上）

### 1. unprivileged LXC 里没有 `/dev/net/tun` → Tailscale 装不进去

这是最常见的卡点：unprivileged 容器默认不给 TUN 设备，`tailscale up` 会直接失败。
**解法（推荐）**：Tailscale 装在 **PVE 宿主机**上，开 subnet router，容器走宿主 NAT 出去。

```bash
# 宿主机
curl -fsSL https://tailscale.com/install.sh | sh
tailscale up --ssh --advertise-routes=10.0.0.0/24   # 换成你家实际网段
```

这样以后再加机器不用每个容器重装一遍，你在喀山也能 SSH 到宿主再进容器。

### 2. ZFS 的 ARC 默认最多吃掉一半内存

如果 PVE 用的是 ZFS 存储，容器一多就"内存不足"，其实是 ARC 吃的。限死它：

```bash
echo "options zfs zfs_arc_max=4294967296" > /etc/modprobe.d/zfs.conf   # 4GB 上限
update-initramfs -u -k all
```

### 3. 迁移前一定先打快照

`快照 → 改 → 出问题 30 秒回滚`，这是 PVE 最大的价值，别浪费：

```bash
pct snapshot 201 before-migrate && pct listsnapshot 201
# 改坏了：pct rollback 201 before-migrate && pct start 201
```

## 三、容器里的部署顺序

```bash
apt update && apt install -y python3-venv git rsync tmux htop
useradd -m terry && usermod -aG sudo terry

# 铺团队目录（只铺运行必需，历史产出不搬）
rsync -av --partial \
  --exclude 'logs/*' --exclude 'data/papers' --exclude 'skills/*/node_modules' \
  --exclude 'runtime/amika_cp/data/deepseek-profile' \
  /mnt/laptop/AmikaTest/team/  /home/terry/AmikaTest/team/

cd /home/terry/AmikaTest/team && python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

先只跑只读自检，不派活：

```bash
.venv/bin/python proactive.py status
.venv/bin/python channel_health.py tail --interval 600
```

## 四、Windows → Linux 要改的路径（T505 的清单正好覆盖）

| Windows | Linux |
|---|---|
| `C:\Users\Terry\DoubaoWork\AmikaTest\team` | `/home/terry/AmikaTest/team` |
| `D:\AmikaNG\docs\...` | `/srv/amika/docs/...` |
| `pythonw.exe xxx.py` | `.venv/bin/python xxx.py` |
| `start_team_fast.vbs`（VBS 定时拉起） | **systemd unit**（`Restart=always`） |
| 盘符 `C:` `D:` 判断 | `df -h` 挂载点判断 |

## 五、验证清单（过不了就别切主链路）

- [ ] 容器能 `pct enter`，网能通，`ping 223.5.5.5` 正常
- [ ] `proactive.py status` 能读到 board/roster（说明路径改对了）
- [ ] `channel_health.py tail` 能刷出通道状态（说明能连网关）
- [ ] 从喀山 SSH 进容器，延迟与丢包在判据内（RTT ≤ 250ms、丢包 < 1%）
- [ ] 打一次快照并成功回滚一次（证明回滚链路可用）

## 六、先别做的事

- 不要在容器里接 DeepSeek 无头浏览器（Windows 的 msedge + 登录档案在 Linux 上不成立，要重做 Playwright + 重新登录）
- 不要切 Copilot 主通道（登录态在笔记本浏览器档案里，切之前要挑你在电脑前的时间重新走一遍浏览器授权）
- 不要把 36 盘位、GPU、万兆一起搞进来——这台机器现在的任务只有一个：让团队 24 小时不停