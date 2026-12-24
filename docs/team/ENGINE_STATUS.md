# 引擎状态与 Copilot 恢复手册

> 最后更新：2026-12-24 20:35（Europe/Moscow）
> 状态：**已恢复**。Copilot 全部模型回线，团队主引擎与网关 `/v1` 均实测通过。

## 一、结论与实测证据

| 检查项 | 结果 | 证据 |
|---|---|---|
| `copilot status` | 已登录，可直连 | 帐号 `1397093231@qq.com`，令牌约 24 小时有效，可自动续期 |
| CLI `claude-opus-5.5` | 通 | `python -m amika_ng copilot --model claude-opus-5.5 ask "…"` → 「Copilot 通道已恢复。」 |
| CLI `gpt-6.2-sol` | 通 | `--model gpt-6.2-sol ask "…"` → 「二号通道正常。」 |
| 网关 `/v1/chat/completions` | 通 | `model=claude-opus-5.5` → 「网关的 claude 通道已恢复。」 |
| 团队主引擎 | 通 | `orchestrator.py ask moyan "…"` → 「主引擎已回线。」 |

## 二、根因：设备码令牌会被通道 403

`copilot_direct.py` 第 58 行原注释即已写明：**substrate.office.com 聊天通道会 403 掉设备码客户端换来的令牌**。

- 设备码 client：`d3590ed6-52b3-4102-aeff-aad2292ab01c`（公用客户端）→ 登录成功、能拿到 token，但调用聊天通道返回 401/403，表面报 `CopilotAuthRequired`。
- 真正可用的 client：copilot.com 网页用的 broker SPA `4765445b-32c6-49b0-83e6-1d93765276ca`，必须走 **authorization_code + PKCE(S256)**，换令牌时必须带 `Origin: https://copilot.com`（`_http_post_form` 已内置该分支）。

这解释了历史故障"登录成功但一问就被拒"。

## 三、可复现恢复步骤

1. **登录微软账号**（Edge）：`login.live.com` → 输入账号 → 「使用另一种方式登录」→「将代码发送到 1397093231@qq.com」→ 填 6 位邮箱验证码。成功后落到 `account.microsoft.com` 主页。
2. **生成 PKCE 并授权**：`client_id=4765445b-…`、`redirect_uri=https://copilot.com/spalanding`、`scope=https://substrate.office.com/.default openid profile offline_access`、`response_mode=query`、`code_challenge_method=S256`，authority tenant `9188040d-6c67-4c5b-b112-36a304b66dad`。
   浏览器打开后选账号 → 回调到 `copilot.com/spalanding?code=M.C552_BAY...&state=…`，从地址栏取 `code`（`%24` 还原为 `$`）。
3. **换令牌**：`POST /oauth2/v2.0/token`，`grant_type=authorization_code`、`code`、`code_verifier`、`client_info=1`，带 `Origin: https://copilot.com`。成功返回 `scope = substrate.office.com/.default + M365.Access`，`expires_in=86399`。
4. **令牌落到两处**（关键，最容易漏）：
   - 仓库：`AmikaNG/data/copilot/token.json`
   - 网关根：`C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\data\copilot\token.json`
   `gateway_launcher.py` 把 `AMIKA_ROOT` 固定为 `AmikaTest\runtime\amika_cp`，**读的不是仓库目录**；只写仓库那份会让网关持续 503。
5. 令牌字段：`access_token / refresh_token / oid / account / scope / expires_at / saved_at / client_id`。其中 `client_id` 必须是 broker 那个，否则续期会退回设备码客户端、再被 403。

## 四、日常运维

- 有效期 24 小时，到期前 300 秒自动用 refresh_token 续期；只要每天有调用就不会掉线。
- 两份 token 各自续期、可能漂移；哪个入口报 401，就把另一份最新的复制过去。
- 凭据安全：`data/` 已被 `.gitignore` 覆盖（`git check-ignore -v data/copilot/token.json` 命中 `.gitignore:7:data/`），token 与验证码都不入库、不写日志。

## 五、团队降级策略（保留备用）

- `team/roster.json` 六人带 `model_fallbacks`：deepseek-v4-pro → glm-5.3 → deepseek-v4.1-flash-1214，主引擎不可用时自动降级。
- `identity()` 已改为"不要声称具体引擎型号"，避免兜底被说成原引擎。
- `identity()` 措辞改动需值守重启才生效；本机结束进程会弹系统授权卡，故不主动重启。