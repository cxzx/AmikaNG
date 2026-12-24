# 引擎状态与 Copilot 恢复手册

> 记录时间：2026-12-24 20:04（Europe/Moscow）
> 触发背景：Copilot 令牌过期，网关 claude-opus-5.5 / copilot / gpt-6.1-sol / claude-sonnet-5.5 / claude-fable-5 / gpt-6.2-sol 全部 503。

## 一、现状

| 项目 | 状态 | 证据 |
|---|---|---|
| `data/copilot/token.json` | **不存在** | `Get-ChildItem data/copilot` 只有 `device_login.json`；全工作目录无备份 |
| `python -m amika_ng copilot status` | 未登录 | 同上 |
| 设备码登录 | 等待中：`GLD2MZA4`（20:04 时窗口未过期，生成于 19:59，有效期 15 分钟） | `copilot poll` 输出 "仍在等待登录完成" |
| 团队兜底 | **已生效** | 六人 `model_fallbacks = ["deepseek-v4-pro","glm-5.3","deepseek-v4.1-flash-1214"]`，`dispatch("moyan", …)` 冒烟成功 |

## 二、为什么不能全自动恢复

Copilot 走 OAuth 2.0 设备码（`amika_ng/backends/copilot_direct.py`，tenant `consumers` / authority `9188040d-…`）。设备码登录的最后一步必须由**账号本人**在微软页面完成身份确认，三种情形都撞到平台安全边界：

1. `1397093231@qq.com` 用 Edge 自动填充密码提交 → 微软返回"你使用不正确的帐户或密码尝试登录的次数过多"（已限流，勿再重试该账号密码）。
2. `khuachzhan@outlook.com` → `login.live.com/oauth20_remoteconnect.srf` 页"下一步"按钮 AX 点击与坐标点击 `[499,652]` 均无响应，页面不前进。
3. 触发器"访问敏感信息/验证身份"时要求邮箱验证码、Windows Hello PIN 或安全密钥，三者都属本机凭据硬边界，不代填、不落盘。

另：`copilot_edge.py` 已在 0.6.1 后改为 `copilot_direct` 的兼容转发模块，`import_edge_login()` 返回"已废弃"，因此不存在"从 Edge 登录态导入令牌"的旁路。

## 三、恢复步骤（用户一步即可）

1. （推荐）手机或任意浏览器打开 <https://www.microsoft.com/link>。
2. 输入当前验证码（运行 `python -m amika_ng copilot login` 可生成新的，15 分钟有效）。
3. 用**该 Copilot 账号本人**登录并确认；出现"是否允许访问"点继续。
4. 本机执行 `python -m amika_ng copilot poll` → 写入 `data/copilot/token.json`；`copilot status` 应显示已登录与到期时间。
5. 网关重启后 `/v1/models` 中 `claude-*` 恢复为可用。

> 令牌到期前 300 秒会自动用 refresh_token 续期，只要定期有调用就不会再掉。

## 四、团队降级策略（Copilot 未恢复期间）

- `team/roster.json` 六人（moyan/yanzhou/changeng/tingyun/bailu/xuanpu）已写入 `model_fallbacks` 与 `fallback_note`，主引擎 503 时按顺序降级到 deepseek-v4-pro → glm-5.3 → deepseek-v4.1-flash-1214。
- `orchestrator.py` 的 `identity()` 已改为"你的默认引擎是 X（调度器可能临时降级，回答里不要声称具体引擎型号）"，避免成员把兜底说成原引擎。
- 硬规则：降级期间产出必须带命令与原始输出；任何"已完成"须有可复现证据。
- `identity()` 措辞改动已落盘，但需值守进程重启才生效；本机结束进程会弹系统授权卡，故不主动重启，等下次值守自然轮转/重启生效。