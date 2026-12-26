# Copilot 直连通道恢复记录（2026-12-26）

## 结论先行

团队里的 `claude-opus-5.5 / claude-sonnet-5.5 / gpt-6.1-sol / gpt-6.2-sol` 全部走本仓库的
`amika_ng/backends/copilot_direct.py`（substrate Chathub 直连）。2026-12-25 起这套通道全挂，
**根因不是"微软服务挂了"，也不是"设备码登录失败"**，而是两层叠加：

| 层 | 现象 | 根因 |
| --- | --- | --- |
| 令牌层 | 日志 `HTTP 400 invalid_grant` | 旧 refresh_token 被吊销 |
| 令牌层（第二次） | `AADSTS90023 Cross-origin token redemption …` | 设备码兑换请求带了 `Origin: https://copilot.com`，被判定跨域换令牌 |
| 通道层 | 重新登录后 `WebSocket 握手失败 HTTP/1.1 403` | **设备码公共客户端换来的令牌没有 Chathub 权限**；必须用 copilot.com 网页自己的 broker 客户端（SPA + PKCE） |

前两层修好只代表"能登录"，第三层才是"能用"。

## 能用的路径：broker + PKCE 授权码

`copilot_direct.py` 里已有常量，但此前没有实现流程：

- `BROKER_CLIENT_ID = 4765445b-32c6-49b0-83e6-1d93765276ca`
- `BROKER_REDIRECT_URI = https://copilot.com/spalanding`
- `BROKER_AUTHORITY = https://login.microsoftonline.com/9188040d-6c67-4c5b-b112-36a304b66dad`
- `TOKEN_ORIGIN = https://copilot.com`（**兑换/续期时必须带**，否则报 PKCE required）

操作（已固化为 `tools/copilot_broker_login.py`）：

```powershell
python tools/copilot_broker_login.py start          # 打印 authorize 链接（含 code_challenge）
# 在已登录微软账号的 Edge 里打开链接 → 选账号 → 同意
# 浏览器跳到 https://copilot.com/spalanding?code=… ，复制整条地址
python tools/copilot_broker_login.py finish "<回跳地址>"
python tools/copilot_broker_login.py check           # 应显示 broker（可连聊天通道）
```

令牌落在 `runtime/amika_cp/data/copilot/token.json`（网关 `AMIKA_ROOT` 决定）。

## 实测证据（2026-12-26 12:3x）

- 设备码令牌：`wss://substrate.office.com/m365Copilot/Chathub/...` → `HTTP/1.1 403`
  （响应头 `X-BEPartition: SYD\WW`，body 为空；换 9188040d tenant 仍 403）
- broker 令牌：同一 URL 握手成功，`ask()` 返回"收到"；`refresh_access_token()` 成功，
  `client_id` 保持 broker，续期后对话仍正常；网关 `/v1/chat/completions` 指定
  `claude-opus-5.5` 返回"收到"。

## 其他排错要点（避免重复踩）

1. `_http_post_form` 的 `Origin` 头必须按客户端类型分流：设备码客户端（非 SPA）**不能带**；
   broker（SPA）**必须带** `https://copilot.com`。两端反了各报一种错。
2. 网关加载的代码是 `REPO = …\chats\2026-12-20\new-chat\AmikaNG`，不是 `AmikaTest\amika_ng`
   （那是旧副本）。改代码要改仓库这份，`AmikaTest\team` 侧只做编排。
3. `AmikaTest` 根目录不是 git 仓库，`git log` 在这里会失败，别误判成"代码没版本"。
4. 设备码登录会触发微软风控要邮箱验证码；QQ 邮箱在桌面 Edge 里已登录，可自己取码，
   不需要用户把 6 位数字念出来。
5. device code 只能兑换一次；兑换失败（例如 90023）时 `data/copilot/device_login.json`
   会被删掉，需要重新 `start`。
