# 引擎状态与 Copilot 恢复手册

> 最后更新：2026-12-28 12:20（Europe/Moscow）
> 状态：**已恢复并内置化**。Copilot 登录已内置为「OAuth 2.0 浏览器授权码 + PKCE」，设备码流程与一次性脚本 `tools/copilot_broker_login.py` 已删除；详见文末第八节。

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

## 三、可复现恢复步骤（历史手工记录；2026-12-28 起已由内置命令取代，见第八节）

> 以下第 1–5 步是内置化之前的排障手工记录，保留作背景；日常重新登录直接用 `python -m amika_ng copilot login` + `copilot finish`，或在设置中心「AI 接口 → Microsoft Copilot」点『登录此微软帐号』/『完成登录』。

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
## 六、`InvalidCopilotUserRegion` 的真因（2026-12-24 复查，覆盖第二节的旧判断）

**症状**：令牌有效、配额正常，但每轮都返回

```
Microsoft Copilot 返回错误：你所在的区域不支持 Copilot。
Microsoft Copilot 返回错误：Copilot isn't available in your region.
```

**原始响应（直连协议帧抓取，`%TEMP%\cp_frames.txt`）**：

```json
{"result":{"value":"ForbiddenRequest","message":"你所在的区域不支持 Copilot。","errorCode":"InvalidCopilotUserRegion","serviceVersion":"1.0.03642.75780"}}
```

同一帧里的配额表（`GPT63SupernovaQueryDaily`、`DeepSeekQueryDaily`、`CostQuota":{"remainingAllowance":50}`）说明账号、令牌、额度都正常，被拒的只有「用户区域」这一个维度。

**真因**：机场订阅 profile 里有一条 `DOMAIN-SUFFIX,office.com,DIRECT`（运行时配置第 424 行）。Copilot 的聊天通道是 `wss://substrate.office.com/...`，命中该规则后 **绕过代理、从本机本地出口（俄罗斯）直连**，微软据此判 `InvalidCopilotUserRegion`。与香港无关，也不是令牌问题：香港本身支持 Copilot，账号就是用香港 IP 订阅的。

**修复**：把 Copilot 的三个域名强制走机场节点（`一元机场` 组），规则必须排在 `office.com,DIRECT` 之前：

```yaml
- DOMAIN,substrate.office.com,一元机场
- DOMAIN-SUFFIX,copilot.microsoft.com,一元机场
- DOMAIN-SUFFIX,copilot.com,一元机场
```

写入位置：`profiles/mtYCPp8aencx.yaml`（Remote File 的 merge，`prepend-rules`）。要让改动立刻生效而不重启 Clash Verge，可通过 sidecar 的 named pipe 调 mihomo API 重载：

```powershell
# pipe 名见 clash-verge.yaml 的 external-controller-pipe（实测为 ...-production-...，不是 release-）
# PUT /configs?force=true，body 为 {"payload":"<整份运行时 yaml>"}
# path 方式会被 SAFE_PATHS 拒绝（只允许 ProgramData 下的 runtime 目录），payload 方式可用
```

**复测证据（2026-12-24 22:37）**：

| 项 | 结果 |
|---|---|
| 直连协议（`claude-opus-5.5`） | `RESULT OK: '通了'` |
| 网关 `/v1` `claude-opus-5.5` | `OK: 通了` |
| 网关 `/v1` `gpt-6.2-sol` | `OK: 通了` |
| 网关 `/v1` `sonnet-5.5` | `OK: 通了` |

**复发防护**：切换订阅或重启 Clash Verge 会重新渲染配置，merge 里的 `prepend-rules` 会一并带上。若再次出现该报错，先确认运行时配置 `rules:` 首行是否还有 `substrate.office.com` 这条；没有就说明 merge 没被应用。
## 七、DeepSeek 重登（2026-12-24 22:5x，已完成）

**症状**：`providers['deepseek-web'].token` 仍在，但 `GET /api/v0/users/current` 返回 `{"code":40003,"msg":"Authorization Failed"}`，即令牌已作废。

**卡点**：点「发送验证码」前有 hCaptcha（出现过「点破坏行规律的元素」「选正在游泳的动物」「点不符合列规律的对象」三种题，均两页）。这道人机验证不能代过，必须账号本人操作。

**恢复流程（已实测跑通）**：

1. 用专用档案起一个普通 Edge 窗口（独立 user-data-dir，不碰日常标签页）：
   ```powershell
   Start-Process "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" `
     -ArgumentList "--user-data-dir=<repo>\data\deepseek-profile","--new-window","https://chat.deepseek.com/sign_in"
   ```
2. 用户本人在窗口里填账号密码、过 hCaptcha、填邮箱验证码，进入对话页。
3. 只读取令牌，不启动自动化浏览器：
   ```python
   from amika_ng.backends import deepseek_login as dl
   cands = dl.tokens_from_local_browsers(extra=Path(repo) / "data" / "deepseek-profile")
   tok = dl.first_valid_token(cands)   # 内部用 users/current 逐个校验
   ```
   本次实测：候选 3 个，仅 1 个有效（64 字符，尾 `MudLND`）。
4. 写入两处配置的 `providers['deepseek-web'].token`（仓库 `config.json` + 网关 `runtime/amika_cp/config.json`），并置 `auto_login=true`；写入前各留 `.bak-dstoken-<时间戳>`。
5. 关掉该 Edge 窗口释放档案锁（`_ProfileLock` 会独占 `data/deepseek-profile`，浏览器占着会导致后续自动续登失败）。

**复测**：

| 项 | 结果 |
|---|---|
| 网关 `/v1` `deepseek-v4-pro` | `通了` |
| 团队 `orchestrator.py ask moyan` | `通道正常` |

**后续**：令牌过期由 `auto_login` + 该档案自动续；如果哪天又报 40003 且自动续登失败，说明档案登录态也过期了，重走上面 1–5 步即可。

## 八、2026-12-28 内置化：浏览器授权码 + PKCE（取代设备码）

- 代码入口：`amika_ng/backends/copilot_direct.py`（`start_browser_login` / `complete_browser_login` / `build_browser_authorize_url`），`copilot_edge.py` 只做转发。
- CLI：`python -m amika_ng copilot login [--prompt none]` 输出授权链接；浏览器授权后把整条跳转地址贴回：`python -m amika_ng copilot finish "<回调地址>"`。
- 设置中心：『登录此微软帐号』生成授权链接并复制到剪贴板，『授权回调地址』输入框粘贴后点『完成登录』。
- 令牌字段与 broker 客户端不变；续期固定使用 broker 客户端并带 `Origin: https://copilot.com`。
- 已删除：设备码登录流程（`start_device_login` / `poll_device_login` / `device_login_status` / `copilot_poll_login`）、Edge 兼容桩（`open_login_window` / `import_edge_login` / `close_browser`）、一次性脚本 `tools/copilot_broker_login.py`。
- 凭据安全不变：token 与 PKCE 暂存都只落 `data/copilot/`，不入库、不写日志。
