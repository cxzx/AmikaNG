# 出站中断事故 · 主控初判（2026-12-26）

> 这是主控（MainAgent）在处置现场的初判记录，供 T592 正式复盘引用。事实与推断分开写。

## 一、现象（观察到的事实）

| 项 | 数值 / 证据 |
|---|---|
| 最后一条成功用量 | `team/logs/usage.jsonl` → 2026-12-26 **15:10:37**（bailu / glm-5.3-flash） |
| 恢复后第一条 | 2026-12-26 **18:39:41**（moyan / claude-sonnet-5.5） |
| 静默时长 | **约 3 小时 29 分** |
| 网关状态 | `/v1/status` 三后端 `last_error` 全为超时；`active_provider=null`、`last_success_at=null` |
| netguard 日志 | 18:37:12、18:37:28 `egress_error: 出口 IP 自检失败：URLError: <urlopen error timed out>` |
| 任务层 | T582 触发 `dispatch_wall_timeout 360s`；orchestrator 18:08:48 以 `code=1073807364` 退出后被守护重启 |

## 二、根因（分两层）

**第 1 层 · 直接诱因：代理节点劣化**
- 客户端：Clash Verge（`verge-mihomo` v1.19.35），mixed-port 7897，当前 profile「一元机场」。
- 选中节点：`🇺🇸美国 02/03 | 专线`。实测：`http(s)://www.gstatic.com/generate_204` 可通（约 0.9s），
  但 `api.ipify.org`、`muchenyun.cn` 等 TLS 目标经代理 **12s 超时**；切换到「故障转移」组（日本 01）后立刻恢复。
- 订阅本身有效：直连拉取订阅 200 / 26470 字节 / 36 个节点，未过期。

**第 2 层 · 放大器：netguard 把 IP 查询接口当硬闸门，且无重试**
- `amika_ng/netguard.py` 原逻辑：`guard()` → `install()`（strict 下代理 TCP 不可达即抛）→ `check_egress()` → `_fetch_ip()`。
- `_fetch_ip()` 只用 `api.ipify.org` / `ifconfig.me` 两个端点，**一次失败即抛**，`strict=true` 时整条调用链 fail-closed。
- 于是「查 IP 的接口抖了」被等价成「出站不安全」，全通道一起停 —— 节点只是劣化，却被放大成 3.5 小时全停。
- 真正该守的红线是**请求必须经代理出去**，不是**IP 查询接口必须活着**。

## 三、已做处置

1. **切节点**：经 mihomo 管道 API 把「一元机场」「GLOBAL」切到「故障转移」组；出口 IP `157.254.23.2` → `212.135.214.5`。
   同步改 `profiles.yaml` 的 `selected`，避免 Clash Verge 重启后回落到坏节点。
2. **新增运维工具** `team/ops/mihomo_pipe.ps1`：Clash Verge 这版只开命名管道、不监听 9097，此脚本用管道访问内核 API
   （`/proxies`、`/group/<name>/delay`、`PUT /proxies/<group>`），已被本次处置验证可用。
3. **改代码** `amika_ng/netguard.py`：
   - 新增 `probe_tunnel()`：经代理 GET `generate_204`（http + https 双端点），只验「隧道通不通」；
   - `check_egress()`：IP 查询失败时先探隧道，隧道通即判定「查询接口故障」，`ok=True` 并写 `egress_ip_unreachable_tunnel_ok` 日志；
   - 隧道也不通 → 仍然 fail-closed 抛错，防泄露红线不动。
4. **验证**：`guard()` 返回 `{'ok': True, 'exit_ip': '212.135.214.5', 'latency_ms': 1203}`；网关 `active_provider=copilot`；
   18:47、18:48 连续两条成功用量（bailu）。

## 四、影响面与遗留

- 影响：3.5 小时零产出；`blocked` 累积到 98 条；5 名成员期间处于零在办（现已全部派活）。
- T582（评议）阻塞原因仅为 360s 墙钟超时 → 已重新入队。
- T583（落实 A）阻塞原因是**真 bug**：trace 目录直接用字面量 `<trace_id>`，Windows 报 `WinError 123` → 已派 T597 修。
- 出口 IP 已变：Copilot / DeepSeek 网页通道可能被判异地登录；DeepSeek 网页版当前仍「三路自动续登都失败」，需人工过验证码。
- 待验证：Clash Verge 重启后是否保持「故障转移」选择（已改 profiles.yaml，但需一次重启验证）。

## 五、这次暴露的系统性缺口（已拆单）

| 缺口 | 单据 |
|---|---|
| netguard 分层是否成立、有没有绕过泄露的缝 | T591（墨岩 评审） |
| 事故复盘归档 | T592（石渠） |
| 代理健康巡检 + 自动切组 | T593（采薇） |
| orchestrator 异常退出后的僵尸 doing 自动复位 | T594（听澜） |
| netguard 回归测试（隧道通不阻断 / 隧道断必须拦） | T595（抱朴） |
| 三层判定写进 ADR/README | T596（溯文） |
| `<trace_id>` 占位符未渲染 | T597（长庚） |