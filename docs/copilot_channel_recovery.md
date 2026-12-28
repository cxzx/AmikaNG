# Copilot 直连通道恢复记录（2026-12-26 排障 → 2026-12-28 已内置）

## 结论先行

`amika_ng/backends/copilot_direct.py` 走 substrate Chathub 直连。**只有 copilot.com 网页自己用的
broker 客户端（SPA + PKCE）换到的令牌才能连上聊天通道**；公共设备码客户端的令牌会被通道 403。
设备码登录流程已从代码中移除（2026-12-28），登录统一走「浏览器授权码 + PKCE」。

| 层 | 现象 | 根因 |
| --- | --- | --- |
| 令牌层 | `HTTP 400 invalid_grant` | 旧 refresh_token 被吊销 |
| 令牌层（历史） | `AADSTS90023 Cross-origin token redemption …` | 非 SPA 客户端换令牌带了 `Origin: https://copilot.com` |
| 通道层 | `WebSocket 握手失败 HTTP/1.1 403` | 设备码公共客户端的令牌没有 Chathub 权限，必须用 broker 客户端 |

## 能用的路径：broker + PKCE 授权码（已内置）

- `BROKER_CLIENT_ID = 4765445b-32c6-49b0-83e6-1d93765276ca`
- `BROKER_REDIRECT_URI = https://copilot.com/spalanding`
- `BROKER_AUTHORITY = https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad`
- `TOKEN_URL = {BROKER_AUTHORITY}/oauth2/v2.0/token`；换令牌 / 续期时带 `Origin: https://copilot.com`
  （否则报 PKCE required）

操作（内置命令，不再需要单独的脚本）：

```powershell
python -m amika_ng copilot login                     # 生成 authorize 链接（加 none 可免手动选帐户）
# 在已登录微软账号的浏览器里打开链接 → 同意
# 浏览器跳到 https://copilot.com/spalanding?code=… 后复制整条地址
python -m amika_ng copilot finish "<回跳地址>"         # 用授权码换令牌并保存
python -m amika_ng copilot status                    # 应显示已登录、令牌剩余分钟数与可自动续期
```

设置中心「AI 接口 → Microsoft Copilot」同样支持：点『登录此微软帐号』生成链接并复制到剪贴板，
把跳转地址粘进『授权回调地址』后点『完成登录』。

令牌落在 `<AMIKA_ROOT>/data/copilot/token.json`（网关 `AMIKA_ROOT` 决定）。

## 实测证据

- 设备码令牌：`wss://substrate.office.com/m365Copilot/Chathub/...` → `HTTP/1.1 403`
  （响应头 `X-BEPartition: SYD\WW`，body 为空；换 9188040d tenant 仍 403）
- broker 令牌（2026-12-28 复核）：同一 URL 握手成功，`ask()` 返回正常；`refresh_access_token()` 成功，
  `client_id` 保持 broker，续期后对话仍正常；网关 `/v1/chat/completions` 指定
  `gpt-6.2-sol` / `claude-opus-5.5` 返回正常。

## 其他排错要点（避免重复踩）

1. `_http_post_form` 现在只服务 broker 客户端，固定带 `Origin: https://copilot.com`。
2. 网关加载的代码是 `REPO = …\chats\2026-12-20\new-chat\AmikaNG`，不是 `AmikaTest\amika_ng`
   （那是旧副本）。改代码要改仓库这份，`AmikaTest\team` 侧只做编排。
3. `AmikaTest` 根目录不是 git 仓库，`git log` 在这里会失败，别误判成"代码没版本"。
4. 令牌文件与 `data/copilot/browser_login.json` 暂存含敏感数据：不进仓库、不打印到日志或回复。
5. 授权码只能兑换一次；`browser_login.json` 中 state 不匹配或超过 10 分钟会被 `complete_browser_login`
   拒绝，需要重新 `copilot login` 生成新链接。