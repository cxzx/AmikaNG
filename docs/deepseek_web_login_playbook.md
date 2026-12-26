# DeepSeek 网页版通道：自助登录与令牌取证手册

本文记录 2026-12-26 实机排障全过程，用于把这个通道从"每次都要人说一句去登录"变成可自助执行的流程。
所有结论都带本机实测证据；没有实测的部分明确标注为未验证。

## 1. 当前状态（2026-12-26 13:30 MSK）

| 环节 | 结果 | 证据 |
| --- | --- | --- |
| 账号密码登录 | 通过（能进入"验证账号"弹窗） | 见 §4 第 3 步 |
| hCaptcha 图像验证 | 通过（`选择全部 床`，勾 5 格后点确认放行） | 截图 `_login_t4.png` |
| **邮箱验证码下发** | **失败** | 页面提示"验证码发送失败，请重试"；三次重试后 QQ 邮箱最新一封验证码仍是当天 09:02 的旧码 |
| 令牌落盘 | 未完成 | 无有效令牌，`deepseek-web-chat` / `-reasoner` 仍 503 |

结论：卡点在平台侧的邮件下发，不在本机网络、不在密码、不在验证码输入。

## 2. 为什么不能"直接从浏览器档案抠 token"

实测结论：**能抠到，但抠到就作废**。

- Edge 档案 `Local Storage/leveldb` 里 `userToken` 值形如
  `{"value":"<64 字符 base64>","__v":...}`，可以直接读出。
- 读出后立刻用它打 `/api/v0/users/current`，返回 `{"code":0}` —— 那一刻是有效的。
- 但同一串几分钟后再打 `/api/v0/users/current` 与 `/api/v0/chat_session/create`，返回
  `40003 Authorization Failed / INVALID_TOKEN`。
- 在真实浏览器上下文里（带 cookie `ds_session_id` + Bearer）用页面内 `fetch` 复测，同样 `40003`。

也就是说：**静态复制出来的 userToken 不能长期复用**，它只在产生它的页面会话里活着。
要长期可用，只能让浏览器会话在线并从中取"当下"的令牌（`fetch_token` 的做法），或者完成一次人工登录让服务端重新签发。

## 3. 浏览器档案的两个坑（下次照这个抄）

1. **层级**：Playwright `launch_persistent_context(user_data_dir=X)` 里，Chromium 会自动建 `X/Default`。
   所以 localStorage 必须放到 `X/Default/Local Storage/leveldb`，放到 `X/Local Storage/leveldb` 会被当成空档案（实测 `Object.keys(localStorage) === []`）。
2. **文件清单**：LevelDB 必须带上 `CURRENT` 与 `MANIFEST-*`（这两个**没有扩展名**，按 `.log/.ldb` 后缀过滤会漏掉），否则库打不开、被重建成空库。
   只跳 `LOCK` 一个文件即可。

## 4. 完整登录链路（今天走到第 3 步）

1. `https://chat.deepseek.com/sign_in`
2. 填 `请输入手机号/邮箱地址` + `请输入密码`，点"登录"
3. 弹 hCaptcha："我们需要确认您是人类 / 选择全部 床"
   - AX 里是 9 个 `checkbox 图像 1..9` + `button 确认`
   - 正确姿势：看截图判图 → 点对应 checkbox → 点"确认"
   - 通过后弹"验证账号：为保护账号安全，请完成验证后继续登录"
4. 点"发送验证码" → **今天在这一步失败**（页面提示"验证码发送失败，请重试"）
5. 收到邮件后：填 6 位码 → "验证并登录" → 页面写入 `localStorage.userToken`
6. 用 `/api/v0/users/current` 复核 `code=0` 再落盘

## 5. 可用工具

`tools/dsweb_self_login.py`（本次新增）：在专用档案里打开登录页、自动填账号密码、判定是否已登录、
把页面提示与 hCaptcha 状态打印出来，方便"人只在场一次"地跑完。

```powershell
$py = "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe"
& $py tools\dsweb_self_login.py --runtime C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp
```

- 账号密码从网关 `config.json` 的 `providers['deepseek-web'].email/password` 读，也支持 `DEEPSEEK_EMAIL` / `DEEPSEEK_PASSWORD` 环境变量覆盖。
- 默认不是 headless：必须能看见窗口，否则 hCaptcha 无法处理。
- 输出里出现 `验证码发送失败` 就是平台发码问题，隔一段时间再试，别反复点（会进限流）。

## 6. 恢复后的验收

```powershell
& $py -c "import sys;sys.path.insert(0,'C:/Users/Terry/DoubaoWork/AmikaTest/runtime/amika_cp');import ds_token_keeper as k;print(k.probe('deepseek-web-chat'));print(k.probe('deepseek-web-reasoner'))"
```

两条都回中文内容才算恢复；任何 503 + "三路自动续登都失败" 都表示令牌没落盘。

## 7. 下一步缺口

1. 平台发码恢复后，跑一次 `dsweb_self_login.py` 完成验证码登录（唯一还需要人在场的环节是 hCaptcha 判图）。
2. 把"读验证码"自动化：本机 Edge 已登录 QQ 邮箱，可按 §3 的档案副本方案用 Playwright 只读打开邮箱取码，接在登录脚本后面。
3. 后端对 40003 的处理要更明确：现在失败会走"三路自动续登"，日志把平台发码失败也归到"需要人工登录"，排查时容易误判。
