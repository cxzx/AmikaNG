# 外部文献站 xueshu789 使用说明（团队内部，勿外传）

老板已付费提供的外部学术文献检索/下载站，卡密保存在 `team/secrets/xueshu789.json`（只有本机有，禁止写进任务单、transcript、journal、群消息或任何对外文本）。

## 站点
- 首选：`http://www.xueshu789.cc`（HTTPS 握手在部分环境不稳，用 http）
- 备用：`http://175.27.157.42`（实测可登录）
- 登录：POST `/login`，字段 `enews=login&ecmsfrom=9&username=<卡号>&password=<密码>`（帝国 CMS 风格）
- 登录后首页跳到 `/dbList/1`：中文数据库 `/dbList/1`、英文数据库 `/dbList/2`、医学数据库 `/dbList/3`；每项是 `/dbItem/<id>`，点开后会 JS 跳转到对应库（如入口一 → 万方 `https://www.wanfangdata.com.cn/`，知网 PDF 入口等）。
- 站内声明：资源来自互联网，仅限个人学术交流，版权归原机构/作者。

## 团队工具
在 `C:\Users\Terry\DoubaoWork\AmikaTest\team` 下：

```powershell
python tools\xueshu789.py login          # 验证卡密是否仍有效（只输出 ok/cookies 名）
python tools\xueshu789.py list           # 列出 中文/英文/医学 数据库入口 id + 标题
python tools\xueshu789.py entry 17       # 用团队浏览器档案 team\browser\profile_xueshu789 登录并打开入口，返回最终 URL/标题/正文/链接/截图
python tools\xueshu789.py open <url>     # 带登录态打开任意 URL
python tools\xueshu789.py tip            # 打印不含卡密的简要说明
```

- 依赖：本机 `playwright` + Edge（msedge）通道，无需下载 Chromium。
- `entry` 第一次会新建持久档案并自动填表登录，之后 cookie 保留在 `team\browser\profile_xueshu789`。
- 实测：`login` 返回 `ok:true`，cookies 含 `PHPSESSID`、`user`；`entry 17` 成功跳到万方首页并落盘截图 `team/out/xueshu789/`。

## 团队使用规矩
1. 先查本地库：`data/medical/cn`（15 份中文医学 jsonl）、`data/medical/en`（11 份 PubMed jsonl）、`data/books/index.sqlite3`、`docs/study/`、`docs/academic/`、`docs/datasets/*.manifest.json`。
2. 本地没有的，再用 `tools/xueshu789.py` 或 `[[search:关键词]]` / `[[fetch:url]]` 联网找。
3. 下载/摘录的文献必须落盘（`docs/academic/` 或 `research/fetched/`），写清题名、作者/机构、年份、来源 URL、检索日期；不要整本转载受版权保护的内容，只做研究引用摘要。
4. 卡密只在本机 `team/secrets/xueshu789.json`，任何任务输出/日志里都不得出现卡号或密码。