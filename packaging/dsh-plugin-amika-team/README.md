# dsh-plugin-amika-team

把「青龙研发组」的团队状态直接搬进 DSH NEXT 侧栏，不用另开浏览器。

## 它显示什么

侧栏固定一项「青龙研发组」，点开是整页面板（每 10 秒自动拉取，右上角可手动刷新）：

- 顶部 KPI：进行中 / 已完成 / 待办
- 花名册卡片：姓名、岗位、主模型、兜底链、个人任务分布
- 进行中、最近完成（8 条）、待办（前 12 条）
- 日志：`logs/journal.jsonl` 尾部 25 条

## 数据从哪来

直接读团队目录（默认 `C:\Users\Terry\DoubaoWork\AmikaTest\team`），可用环境变量 `AMIKA_TEAM_DIR` 覆盖：

| 文件 | 用途 |
| --- | --- |
| `roster.json` | 团队名、成员、岗位、模型与 `model_fallbacks` |
| `board.json` | 任务列表、状态、负责人、完成时间 |
| `logs/journal.jsonl` | 调度日志尾部 |

**只读**：插件从不写 `board.json`，不会和 `orchestrator.py` 值守抢写。

## 提供哪些入口

宿主半边挂在 DSH 自己的 webServer 上（同源，无需 CORS，也不依赖 Amika 网关是否在跑）：

- `GET /amika-team/api/summary` — JSON（面板用这个）
- `GET /amika-team/page` — 自带样式的纯 HTML 版，10 秒自动刷新，方便在外部浏览器核对同一份数据

## 安装

- 安装器：`integrate-dsh.ps1` 会自动把它放进 DSH 的 desktop profile（`node_modules/dsh-plugin-amika-team`）、在 `package.json` 的 `dependencies` 与 `dsh.profile.bundles` 登记，并在 `cordis.patch.yml` 插入 `amika-team` 条目。
- 手工：把本目录拷到 `<DSH_HOME>\profiles\desktop\node_modules\dsh-plugin-amika-team`，再在 `cordis.patch.yml` 追加：

```yaml
- insert:
    - id: amika-team
      name: "dsh-plugin-amika-team"
```

DSH 的 HMR 会直接重载，无需重启；旧版本 DSH 需重启一次。

## 结构

```
package.json        # dsh.bundle.patch → cordis.patch.yml；dsh.client → 浏览器半边
index.mjs           # 宿主：读团队目录 + 注册 /amika-team 路由
client.js           # 浏览器：window.__ModuleLoader__.load 的侧栏面板
cordis.patch.yml    # 插件条目
```

`client.js` 只用 React（由 DSH 注入），不引第三方依赖、不加载远程资源。