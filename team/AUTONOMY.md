# 青龙研发组 · 24 小时自主值守与代码落盘

## 三条硬要求：自主 / 主动 / 创造性（老板 2026-12-26 定，引擎 `proactive.py`）

**自主 = 谁说了算。** 每条活的目标、路径、验收口径由成员自己定，老板只接汇报。机制：每人每周至少 1 条
`自主｜` 任务，派下来时只是一张空白纸（"①目标 ②为什么是它 ③验收口径 ④对齐哪条线"），成员第一动作是把它写成
自己的目标再开干，允许改标题、改口径，不许回问老板"我该做什么"。

**主动 = 什么时候动。** 不等派单，也不等催。机制：`doing=0` 而名下有活 → 判定为"人没动不是没活"，引擎把其最高优先
待办提到 `priority=1` 并记 `proactive_kick`，调度器下一轮先给他；手上一件没有的人 → 当场补一条自己的活，不许空转。
判定口径写在 `proactive.py status`：闲置名单、闲置却有待办、真空转三列必须能一眼看出。

**创造性 / 创新性 = 不做换皮。** 三轨并行，每轨每日 ≥2 条，验收口径各不同，不共用一把尺：

| 轨道 | 意思 | 验收口径（缺一不算完） |
|---|---|---|
| `创造｜` | 0→1，此前仓库里不存在 | `git grep` 同类改动前为空 + 一次真实 stdout + 存在性校验 |
| `研发｜` | 未知→已知，原理/架构突破 | 改造前后可对比的数字（阈值/提升/耗时/成本）+ 样本量与命令 |
| `开发｜` | 方案→产品，稳定可用可回滚 | 可执行命令 + 产物路径与 sha256 + 一次从零安装→跑通 + 回滚步骤 |

判断"创造"有没有真发生看存在性（改动前 grep 为空），不看标题写没写"创新"；判断"开发"有没有真交付看发布动作
（版本号、安装包、e2e、回滚、迁移），不看 done 任务总数。

每天每条线的会上，主持人要问三句：今天你自己要推进什么（自主）／哪个问题你先出手（主动）／这条活能不能做成
以前没有的东西（创造）。三问没答完的会不算开完。

## 现在怎么跑

| 组件 | 路径 | 作用 |
|---|---|---|
| 守护进程 | `team/forever.py` | 拉起并盯住 `orchestrator.py loop`，崩溃 20s 后自动重启，日志超 20MB 切分 |
| 值守循环 | `orchestrator.py loop --interval 300 --batch 1 --min-pending 2` | 每 5 分钟领 1 条待办；待办少于 2 条时从 `backlog.json` 播种新任务 |
| 任务池 | `team/backlog.json` | 预先写好的任务种子（含代码任务），按标题去重，不会重复建单 |
| 看板 | `team/board.json` / `python orchestrator.py board` | 全部任务状态与产出摘要 |
| 日志 | `team/logs/forever.log`、`journal.jsonl`、`transcripts/` | 值守日志、结构化事件、每次发言原文 |

启动（隐藏窗口，不弹授权卡）：

```powershell
Start-Process pythonw.exe -ArgumentList "forever.py" `
  -WorkingDirectory "C:\Users\Terry\DoubaoWork\AmikaTest\team" -WindowStyle Hidden
```

停止：

```powershell
$pid = Get-Content C:\Users\Terry\DoubaoWork\AmikaTest\team\logs\forever.pid
taskkill /PID $pid /T /F
```

## 代码任务怎么落盘

`orchestrator.py add ... --mode code` 建的代码任务走这条链路，不是"只给建议"：

1. 调度器把任务点名的文件（只读、截断）贴进上下文；
2. 成员必须用 ```file:相对路径 围栏给出**整份文件内容**；
3. 落盘前边界检查：只允许 `amika_ng / experiments / scripts / tests / docs / team`，单次 ≤4 个文件、单文件 ≤160KB；`data/`、`runtime/`、`.git/`、构建产物一律拒绝；
4. 写前备份到 `team/backups/<时间戳>/`；
5. 自动校验：`.py` 跑 `py_compile`，改到 `tests/test_*.py` 就跑该测试文件；
6. 任一项不过 → **整批回滚**，任务标 `blocked` 并写清失败原因；通过才标 `done` 并附落盘报告。

已验证：T113（松间·学习笔记索引）真实写入 `docs/learning_index.md`，journal 有 `code_applied` 记录。

## 安全阀

- **预算**：当日花费达到 `usage_config.json` 的 `daily_alert_yuan`（默认 5 元）就暂停领新活，日志写 `budget_pause`；调大该值才会继续烧。
- **回滚**：代码校验失败自动还原，不会留下半成品。
- **单实例**：`forever.py` 用 `logs/forever.pid` + `tasklist` 校验，重复启动直接退出。
- **人工兜底**：所有改动都在 git 仓库里，`git diff` 可整体审阅；不满意直接 `git checkout -- <文件>` 或从 `team/backups/` 取回。

## 每天会自动发生什么

- 09:30 后自动站会（日报进 `team/daily/`，含用量与成本）
- 10:20 后自动学习任务（主题按日期轮换）
- 其余时间：领待办 → 干活 → 代码任务落盘校验 → 待办不足时从 backlog 补

## 注意

- 成员有只读工具循环（`[[read:相对路径]]`、`[[list:相对目录]]`、`[[grep:正则]]`、`[[test:tests/test_x.py]]`，单任务读额度 40KB），代码任务会先把相关文件贴进上下文再要求出整份文件；
- 写盘是"整份文件替换 → 备份 → py_compile/相关测试 → 失败整批回滚"；单任务最多 4 个文件、160KB，大文件仍会被截断，代码任务优先新增小文件。
- 没有任何"自评通过"：跑不过测试就是 blocked，不允许把失败写成 done。

## 每日自排计划（团队自己定开发计划）

- `plan_day()`：读看板最近的 done/blocked/pending 建上下文 → 云迟（PMO）出 5 条 JSON 草案 → 墨岩（CTO）以技术负责人身份删重复、删不能验收的、重排优先级并补验收标准 → 校验（owner 必须在花名册、mode 只能是 code/text、priority 1–3、标题去重、上限 5）→ 写 `daily/plan-YYYY-MM-DD.md`（含 PMO 原始草案与 CTO 评审原文）→ 入看板 → journal 记 `plan_day`。
- `loop` 每轮都会先尝试当日计划，当天文件已存在就跳过；想强制重排：`python orchestrator.py plan --force`。
- 领活按 `priority` 升序、同优先级按 id，`batch` 控制并发。

## tools 语法（成员可用，只读 + 跑测试）

| 指令 | 作用 | 边界 |
| --- | --- | --- |
| `[[read:docs/x.md]]` | 读仓库内文件 | 单文件 4KB、单任务 40KB |
| `[[list:tests]]` | 列目录 | 仓库内相对路径 |
| `[[grep:judge_eval]]` | 全仓正则搜索 | 最多 40 条命中 |
| `[[test:tests/test_x.py]]` | 跑指定测试文件（pytest） | 只允许 `tests/test_*.py`，回贴尾部 1200 字 |
| `[[shell:命令]]` | 在本机仓库目录执行一条真实命令（PowerShell） | 白名单：python/pytest/git/node/npm/dir/type/Get-ChildItem/Get-Content/Select-String/Test-Path；危险清单（删除/格式化/关机/改注册表/强推）直接拒绝；超时 240s，回贴尾部 1600 字 |
| `[[find:查询词]]` | 本地记忆索引全文检索（记忆/转录/journal/docs） | 本地 SQLite 倒排索引，中文二元切分 + IDF 打分；零 token、不联网 |
| `[[digest:相对路径]]` | 长文本地摘要（md/txt/py/log/docx/xlsx/pdf/html） | 抽取式（大纲 + 关键句 + 数字句加权），不调用任何模型 |
| `[[fetch:url]]` | 取网页/接口文档正文 | 仅 http/https，拒内网与回环；限 200KB；1 天磁盘缓存 |
| `[[screen:]]` `[[windows:]]` `[[ssize:]]` | 截屏、列可见窗口、取分辨率 | 只读层，默认开；截图落 `team/runtime/screens/` |
| `[[remember:一句话]]` | 写进自己的长期记忆 | 立刻进 `memory/<id>.md`，下一轮即可被 `[[find:]]` 检索到 |

代码落盘边界：只允许 `amika_ng/ experiments/ scripts/ tests/ docs/ team/`；禁 `data/ runtime/ .git/ outbox/ transcripts/ __pycache__/ build/ dist/`；越界直接拒绝并 blocked。

## 本地能力插件（补聊天模型短板，省 token）

代码在仓库 `scripts/team_plugins/`（git 管版本），测试在 `tests/test_team_plugins.py`（11 条）。调度器按需 import，不需要重启即生效。

| 插件 | 补的短板 | 省了什么 |
| --- | --- | --- |
| `memindex.py` | 老 `recall` 只数关键词次数，不分 IDF、不切中文；转录/journal 进不来 | 检索走本地索引，0 token |
| `longdoc.py` | 老 `long_digest` 只能读 txt/md，每段打一次 copilot，6 万字=7 次付费调用 | 抽取式摘要，0 次调用；支持 docx/xlsx/pdf/html |
| `patcher.py` | 整份重写导致多文件行粘连 `SyntaxError`（T140）；改一行也要重发整文件 | 只发改动块，落盘前 `compile()` 门禁，失败整批回滚 |
| `fetcher.py` | 成员完全断网，写接口靠记忆=会编 | 取真实文档正文，带缓存 |
| `screen.py` | 没"眼睛"，看不到界面状态 | 截图/窗口只读；键鼠写入需 `TEAM_ALLOW_GUI_INPUT=1` 才开 |
| `deliver.py` | 只会写 .md，交付物要人工转 | md → docx，表格 → xlsx |
| `model_rd.py` | 自研训练/评测/量化/语料/分词是库里函数，成员只能手拼 shell，参数一错白跑一轮 | 6 个固定动词，白名单参数，输出「数字 + 路径 + 结论」 |

### 大模型研发插件（`[[mrd:命令 参数]]`）

| 命令 | 干什么 | 真跑证据（2026-12-24 实测） |
| --- | --- | --- |
| `mrd:corpus` | 语料体检：条数/字数/重复率/短答占比 | 133 条、3,811 字、重复率 0%、短答 42.1% |
| `mrd:tok vocab=760` | 真训一次词表，看压缩率 | 词表 760、0.95 字符/token（语料太小，压缩率偏低） |
| `mrd:quant bits=4` | FP4 块量化真算压缩率与 L2 误差 | 192KB → 25.5KB（7.5×），误差 11.8%（随机张量最坏情况） |
| `mrd:ckpt` | 权重/分词器/meta 是否在、多大、何时改 | 权重 472KB、params 129,088、steps 10、val_loss 6.635 |
| `mrd:train steps=10` | 小步真训练（上限 200 步） | 10 步 19.0s，params 129,088，产出落 `data/selfmodel/` |
| `mrd:eval n=200` | 现有权重跑验证集 loss/ppl | 133 条样本，loss 6.5811，ppl 721.35 |

边界：不跑全量训练（CPU 机，全量要小时级）；拿不到数就报错，不写"预期提升"；语料/权重不出本机。

### 还没包进来、因为缺前置条件的

- **蒸馏**（`distill.py`）：要有 teacher 通道和成对语料，走模型调用才有意义，等定哪条通道当 teacher。
- **判分评测**（`judge_eval.py`）：要有真实回答集（多模型投票），现在只有单模型输出，先攒样本。
- **部署/导出**（`deploy.py`）：本机没有目标运行时，跨机部署要先定目标环境。

已知缺口（还没补，需要外部条件）：
- 联网**搜索**（不是取单个 URL）：要第三方 key（Bing/Serper）或本地 SearXNG，等定方案。
- OCR / 图片理解：本机没装 OCR 引擎，要么装 PaddleOCR，要么接多模态模型。
- 邮件收发：mail.qq.com 的 TLS 被本机网络掐断，要先修代理规则。
- 语音合成/识别：仓库里有 speech 模块，但没接进成员工具链。

## 成员对这台电脑的权限边界

- 可读：仓库内任意文本/代码/文档；可执行：上面的白名单命令（跑测试、git 查看、构建、启动服务）。
- 可写：仓库内 `amika_ng/ experiments/ scripts/ tests/ docs/ team/`，写前自动备份到 `team/backups/<时间戳>/`，写后 py_compile/测试，失败整批回滚。
- 不可做：删改系统目录、关机重启、改注册表/用户、强推强重置、外发密钥（命中即拒绝并记 `shell_denied`）。
- 每次命令与结果都记进 `logs/journal.jsonl`（`shell_run` / `shell_denied`），可回溯。

## 启停

```powershell
# 起
Start-Process -FilePath "C:\Users\Terry\AppData\Local\Programs\Python\Python311\pythonw.exe" `
  -ArgumentList "forever.py" -WorkingDirectory "C:\Users\Terry\DoubaoWork\AmikaTest\team" -WindowStyle Hidden
# 停（守护 + 子进程整棵）
$pid0 = Get-Content team\logs\forever.pid; taskkill /PID $pid0 /T /F
# 看
Get-Content team\logs\forever.log -Tail 20 -Encoding UTF8
Get-Content team\logs\journal.jsonl -Tail 20 -Encoding UTF8
python orchestrator.py board
```

改完 `orchestrator.py` 必须重启守护（进程不热加载）。

## 职能矩阵（9 人 / 2026-12-24 扩编）

职能族参考 DeepSeek 公开招聘页（ent.deepseek.com，2026-12-24 浏览）登记，**只映射职能分工，不涉及其源码、内部资料或工号体系**（clean-room）。

| 成员 | 岗位 | 引擎 | 兼管职能 |
|---|---|---|---|
| 墨岩 | CTO | claude-opus-5.5 | Agent Harness 架构、AI 云服务解决方案架构、技术裁决与 ADR |
| 云迟 | PMO | gpt-6.2-sol | AI 产品经理、AI 产品运营、数据分析师、AGI 业务管培（梯队轮岗） |
| 松间 | 文档知识库 | claude-fable-5 | 模型策略产品经理、Agent 数据策略（芯片/安全/游戏/具身）、文档与知识库 |
| 青岚 | 视觉与交互总监 | claude-sonnet-5.5 | 前端/客户端（客户端侧）、具身研发（数字人表现）、多模态具身侧 |
| 停云 | 前端工程负责人 | **glm-5.3（×0.025）** | 前端开发、Agent 平台开发、Harness 前端 |
| 白露 | 测试与质量 | gpt-6.1-sol | 测试开发、评测闸门与回归、视觉/语音验收 |
| 长庚 | 后端服务 | copilot | AI 平台运维、IT 基础设施、IDC 与资源台账、超算集群、分布式存储、Agent 弹性计算、训练/推理框架工程 |
| 砚舟 | 数据与训练管线 | deepseek-v4.1-flash-1214 | 预训练数据、数仓基建、预训练（数据）、后训练（数据）、语料质量闸 |
| 玄圃 | 算法研究 | deepseek-v4-pro | 算子/通信/编译器、预训练（算法）、后训练（算法）、Frontier（持续学习/自进化）、多模态算法、Agent 训练框架、AI 搜索算法 |

`roster.json` 里每人多了 `duties` 数组（机器可读），派活关键词见 `orchestrator.py` 的 `rules`：前端/页面/组件/样式/面板 → 停云；界面/交互/表达/桌宠/互动/具身 → 青岚；运维/基础设施/存储/集群/弹性/框架 → 长庚；算子/编译 → 玄圃；产品/运营 → 云迟；策略/文档 → 松间。

## 通道与成本（2026-12-24）

| provider | 模型 | 折扣 | 用途 |
|---|---|---|---|
| `glm` | `glm-5.3`、`glm-5.3-flash` | 官方价 ×0.025 | 停云的代码活、前端实现 |
| `deepseekmc` | `deepseek-v4.1-flash-1214` 等 4 个 | ×0.10 | 在线交互 |
| `deepseekmc-batch` | `batch-deepseek-*` 3 个 | ×0.05 | 批量/离线（`learn`、`long`） |

GLM 是推理型模型，`max_tokens` 给小了会全部烧在推理 token 上、`content` 为空；`call_model()` 已加"content 空则回退 `reasoning_content`"，并在空回复时把 `finish_reason` 与 `prompt_tokens` 写进 journal 便于排查。

## HR：编制自动招聘（知微）

`team/hr.py` 是编制模块，`知微`（glm-5.3，人力资源与编制负责人）代表团队用它。规则化实现，不靠模型拍脑袋：

| 命令 | 作用 |
|---|---|
| `python hr.py status` | 每人待办/进行/阻塞/完成与引擎，一眼看编制负载 |
| `python hr.py demand [--threshold N]` | 谁的在跑任务 ≥N 就产出招聘需求（含负载证据） |
| `python hr.py hire --name 名字 [--post 岗位] [--model 模型]` | 录用：校验模型在网关存在 → 备份 roster → 落册（含 `duties`、`code_model`）→ 建 memory 打底 → 派入职任务 |
| `python hr.py fire --id X --reason ...` | 离职归档：在跑/待办任务退回云迟重派，成员标 `left`，不删历史 |

值守循环每轮调用 `hr.auto_hire(threshold=5)`：

1. 有人在跑任务 ≥5 条 → 触发；距上次录用不足 6 小时则跳过（冷却，防每轮都招）；
2. 花名从 `hr_names.json` 取（与现员不重名），岗位从 `POOL` 里挑团队还没人负责的那一类；
3. 录完立刻 `reload_roster()` 热加载，**不用重启进程**就能给新人派活；
4. journal 记 `hire_demand` / `hire` / `hire_failed`，可回溯谁在什么时候因为什么被招进来。

岗位池当前 6 类：客户端与打包、检索与记忆、评测与数据标注、语音链路、安全与合规、社区与文档外发。招满或不需要时 `auto_hire` 直接返回 None，不会乱招。

### 员工全周期（入职 → 试用 → 转正/延长 → 调岗 → 离职）

`roster.json` 里每人带 `stage`（试用期 / 在岗 / 离职）、`probation_until`、`lifecycle` 时间线；每次动作都追加一条并写 journal。

| 阶段 | 命令 | 行为 |
|---|---|---|
| 入职 | `python hr.py hire --name X` | 落册 + 建 memory 打底 + 派入职任务 + `stage=试用期`（30 天） |
| 试用评估 | `python hr.py review --id X`（`--extend` 延长） | 转正 → `stage=在岗`；不通过 → 试用再延 15 天并记原因 |
| 调岗 | `python hr.py transfer --id X --post "新岗位" [--model m]` | 改岗位/兼管/引擎，时间线记“旧 → 新” |
| 离职 | `python hr.py fire --id X --reason ...` | 在跑任务退回云迟重派，`stage=离职`，历史不删 |
| 查看 | `python hr.py lifecycle [--id X]` | 打印全周期时间线与试用到期日 |

知微的职责按“选、用、育、留、算”落地：选=招聘画像与需求评估，用=岗位匹配与负载调配，育=学习任务与轮岗，留=留存观察与离职预警，算=`python hr.py cost --days 7` 出人均 token 与花费（GLM 按官方价 ×0.025 计价）。

### 行政岗（守拙）

`守拙`（glm-5.3-flash）：日常运营支持、事务与公文流转、后勤与资产保障、跨部门协调、会议与日程统筹。派活关键词：行政/后勤/事务/协调/日程/会议纪要 → 守拙；站会日报与跨成员对账也归他。

### 法务岗（执衡）

`执衡`（glm-5.3）：帮整个项目防风险、做合规，负责项目相关审核。

| 职能 | 落到哪 |
|---|---|
| 合同与协议审核 | 第三方服务条款（沐晨云栈/GitHub/云主机）风险点登记 |
| 开源许可与素材授权 | 依赖清单许可、图片/音视频/音色样本授权台账 |
| 合规与红线审查 | 产品身份口径（仅东方青龙·龙女）、隐私与数据、AI 生成内容标注 |
| 风险台账与预警 | `docs/legal_review.md` 待复核项 + 到期复检 |
| 对外发布物审核 | README/文档/安装包里的许可与声明 |

派活关键词：法务/合规/许可/合同/授权/隐私/版权/侵权/风险/审核 → 执衡。

工具：`python scripts/legal_check.py`（仓库内，只读、不联网、不改文件）做静态自检，6 类规则——密钥明文、身份口径、AI 资产标注、LICENSE、clean-room 第三方版权头、依赖清单；高危项退出码 1 阻断发布。

2026-12-24 首次体检：跟踪文件 1351 个、资产 509 个、LICENSE 有，**高危 0 项**、待复核 45 项（多为文档里“对标华智冰”的历史表述，需按口径逐条确认只作方向对标）。

---

## 自治层（2026-12-24 起）：权限、自己派活、自己开会、自己入库

以前"成员只能聊天、活全由 PMO 手工搬"。现在成员在回复里写动作标签，调度器**真执行**，代码在 `team/autonomy.py`，入口 `python orchestrator.py perm|meet|inbox`。

### 动作标签（文本任务、代码任务、会议发言里都认）

| 标签 | 干什么 | 权限 |
|---|---|---|
| `[[task:标题 \| owner=停云 \| priority=2 \| mode=code \| detail=说明]]` | 自己给自己或同事建任务，进看板排队，值守自动跑 | dispatch（知微可跨岗位招人派活） |
| `[[dm:收件人:一句话]]` | 内部私信，投进 `team/inbox/<成员>.jsonl`，下次该成员被派活时自动贴进上下文 | 全员 |
| `[[meet:议题 \| 人=墨岩,白露,砚舟]]` | 召集小会，各自表态 + 当场派活/私信，纪要落 `team/meetings/` | meet |
| `[[commit:一句话]]` | 把本任务改动 `git add/commit/push` 到 main | git |
| `[[review:APPROVE/REJECT 理由]]` | 审核裁决（审核人用） | review |

### 权限矩阵（roster.json 的 perms，`python orchestrator.py perm` 随时看）

| 成员 | code | review | git | train | dispatch | hire | meet |
|---|---|---|---|---|---|---|---|
| 墨岩 CTO | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ |
| 白露 测试 | ✔ | ✔ | ✔ | | | | ✔ |
| 长庚 后端 | ✔ | | ✔ | | | | ✔ |
| 砚舟 数据训练 | ✔ | | ✔ | ✔ | ✔ | | ✔ |
| 停云 前端 | ✔ | | ✔ | | | | ✔ |
| 玄圃 算法 | ✔ | | | ✔ | | | ✔ |
| 青岚 视觉 / 松间 文档 | ✔ | | | | | | ✔ |
| 云迟 PMO | | | | | ✔ | | ✔ |
| 知微 HR | | | | | ✔ | ✔ | ✔ |
| 守拙 行政 | | | | | | | ✔ |
| 执衡 法务 | | ✔ | | | | | ✔ |

规则：代码任务只能派给有 `code` 的人（派错自动降级为文本任务并注明）；没权限的动作不执行、但会在 journal 里留痕，并回一句"去找谁批"。

### 自动闭环（每条代码任务）

`产出代码 → py_compile/跑测试 → 审核（CTO/白露看 diff）→ APPROVE 才 commit+push main → 复盘`
- 驳回：工作区**回滚**，任务打回 `pending` 并带驳回理由，作者下一轮重做。
- 入库：`autonomy.git_land()` 只提交本任务涉及的文件，不夹带别人的改动。

### 自动盘点与复盘

- 每条任务结束自动向本人要 4 行复盘（结论/卡点/下次更快/遗留风险），落 `team/retro/`，并进长期记忆。
- 看板待办不足时 PMO 自动补活（`refill`），成员也能自己 `[[task:]]` 补，不再等人。
- 站会：`python orchestrator.py meeting`（全员日会+用量台账）；专题会：`python orchestrator.py meet "议题" --members 墨岩,白露`。

### 实测证据（2026-12-24）

- 冒烟：墨岩 `[[task:]]` 建 T151→停云 / T152→砚舟，私信投递成功，守拙派活被拒并有提示（`journal: actions / git_denied`）。
- 会议：2 人小会 2114 字节纪要，会上当场生成 2 条真任务（T151 白露 / T152 守拙），一条因无写码权限被自动降级。
- 真实任务：T151 跑通 `dispatch → outbox/.github/workflows/quality-gate.yml → 复盘 20261224-1434-T151.md`。
- 入库：临时库验证 `git_land` 能 commit（推无 remote 时如实报错）、无权限被拒（`journal: git_land / git_denied`）。

---

## 授权全部下放（2026-12-24 14:40 起）：老板不再按任何按钮

老板原话：「我没有时间操作手机或电脑加大给他们的权限」。所以这件事由主控一次性做完，团队此后自持。

### 新增三档权限（写进 roster.json 的 perms）

| 权限 | 谁有 | 意味着什么 |
|---|---|---|
| `deploy` | 墨岩、长庚、停云、砚舟、白露 | 自己打安装包、自己部署、自己跑发布前检查（shell 白名单加了 iscc/pyinstaller/pandoc/7z/tar/sqlite3/curl.exe/copy/move/robocopy） |
| `gui` | 墨岩、青岚、白露、守拙 | 可截屏 + 键鼠操作本机界面（环境变量 `TEAM_ALLOW_GUI_INPUT=1`，由启动器统一注入） |
| `spend` | 墨岩、云迟 | 预算内自己决定怎么花；每日 ¥30 报警、¥60 硬停（`usage_config.json`） |

`python orchestrator.py perm` 一屏看全 10 项权限（code/review/git/train/deploy/dispatch/hire/meet/gui/spend）。

### 免人工常驻（重启电脑也自己起来）

- 启动器：`team/start_team.py`（单实例、固环境、输出落 `logs/launcher.log`）。
- 自启：`HKCU\Software\Microsoft\Windows\CurrentVersion\Run` 的 `AmikaTeamForever` 指向
  `pythonw.exe start_team.py`。**不写启动文件夹、不建计划任务**（那两种会弹系统授权卡，老板在手机上只能干等）。
- 已验证：注册表值读回一致；14:42 重启后 pid=9832、子进程 30700，`journal` 记 `loop_start interval=240`。

### 不许再写"等老板批"

身份卡（每个成员的系统提示）新增硬规则：老板不看过程只收汇报，写「等老板确认」= 让活停住。只有三条红线要先过内部：① 超当日硬停预算 ② 对外公开发布 ③ 删除数据/仓库历史——这三条找墨岩（技术）+执衡（法务），不是找老板。

### 顺带修掉两个真故障

1. **GLM 空回复**（`glm-5.3-flash` 连续 6 次 `空回复(finish=length, pt=6127)`，守拙的 T152 直接卡死）：`call_model` 收到 `finish=length` 且无内容时把 `max_tokens` 翻倍重试（上限 16000），不再拿同一预算死循环。实测守拙 280 字正常回复。
2. **身份卡瘦身**：文件索引 46→24 条、长期记忆 6000→2500 字，把每轮 prompt 从 ~6100 token 压下来，小上下文模型不再被自己的身份卡撑爆。
3. **启动器单实例竞态**：`start_team.py` 预写 `forever.pid` 会让 `forever.py` 误判"已有实例"直接退出（14:40 那次就是这么假启动的）。改成 pid 只由 `forever.py` 自己写。

## 看屏权限（2026-12-24 追加）
- gui = 只读看屏：[[screen:]] 截图、[[windows:]] 列窗口、[[ssize:]] 分辨率，**全员 12 人已开**。
- 键鼠写入层仍默认关，需环境变量 TEAM_ALLOW_GUI_INPUT=1 才生效（防手滑点掉训练/终端）。
- 无权限时 repo_observe 直接跳过并写 journal 事件 gui_denied。

## 外部平台权限（2026-12-24 追加）：GitHub 与 Kaggle 下放到职能岗

老板原话：「Kaggle 和 github 权限下放到职能相关员工」。已落到权限矩阵 + 保险箱 + 身份卡，不是纸面。

| 权限 | 谁有 | 能做什么 |
|---|---|---|
| `github` | 墨岩 CTO、砚舟（数据/训练）、长庚（后端/运维）、停云（前端）、白露（测试）、玄圃（算法） | 仓库 cxzx/AmikaNG 读代码、开分支、提 PR、提交推送（进 main 仍需 review 通过） |
| `kaggle` | 墨岩、砚舟、长庚、玄圃、白露 | 下载数据集、上传 Dataset、跑 Notebook、查提交与配额（账号 terryzhangku） |

没给的：青岚/松间（只做码与文档，不碰外部平台）、云迟（PMO 不直接动凭据）、知微/守拙/执衡（HR/行政/法务）。

**凭据位置（只在 vault，不入 git、不进日志、不进对话）**
- `team/vault/github.txt` — repo、user、token（repo 读写）
- `team/vault/kaggle.txt` — username、key（Kaggle API Key）

**实测证据（2026-12-24 19:3x）**
- `python orchestrator.py perm` 表格已扩到 12 列，新增 github / kaggle 两列，逐行显示 ✔/·。
- `autonomy.can("moyan","github")=True`、`autonomy.can("qinglan","github")=False`（无权限人确实没有）。
- Kaggle：`python -m kaggle --version` → `Kaggle CLI 2.2.6`；`KaggleApi().authenticate()` → `kaggle auth OK, user= terryzhangku`。
- GitHub：`curl -H "Authorization: token …" https://api.github.com/repos/cxzx/AmikaNG` 返回仓库 JSON；`git ls-remote` 回 `cd03e962…refs/heads/main`，与本地 main 一致。
- 身份卡：`ext_perm_line()` 只给有权限的人注入该段（墨岩/停云有，青岚为空），token 值一律不写进 prompt。

**边界**：公开仓库/公网发布仍是红线②（先过墨岩+执衡）；Kaggle 不刷榜、不搬运他人私有数据集；token/key 泄露即视为事故，需墨岩立即更换。
## 遇到问题：先开会（老板 2026-12-25 第二次定调）

任何问题——通道挂了、钱烧超了、任务两次被驳回、两人意见不一致、需求自相矛盾、
不知道下一步干什么——**第一动作是开会，不是上抛**。

- 成员在回复里写 `[[meet:议题 | 人=墨岩,计然]]`，调度器当场组会，纪要落 `team/meetings/`。
- 代码侧自动组会：`budget_review.py`（今日实花 > 1.5 倍日额度）、
  `problem_meeting.convene()`（任务连续两次驳回时由 orchestrator 自动触发）。
- 冷却：同一 signature 12 小时内只开一次，避免「开会」本身变成烧钱大户。
- 会议产出必须落到动作：`[[task:...]]` / `[[dm:...]]`，只写结论不派活等于没开。
- 三条红线（超硬停线、对外公开发布、删数据）仍要老板知道，但流程是「先内部过 → 再汇报」。
## 学术论文：七段门禁流水线（`paper_pipeline.py`，老板 2026-12-26 要求「团队要能独立写学术论文」）

论文不是"写一篇文章"，是七个能被机器验收的段落。每段一个唯一产物、一个对口负责人、一组硬门禁；
门禁不过不许进下一段，派单时把门禁原文写进任务，成员不用猜标准。

| 段 | 名称 | 负责人 | 产物 | 门禁要点 |
|---|---|---|---|---|
| P0 | 选题与问题定义 | 观澜 | `00_topic.md` | ≥900B，含【研究问题】【为什么现在】【与龙女主线的关系】【目标期刊或会议】 |
| P1 | 文献调研与证据分级 | 溯文 | `01_related_work.md` + `refs.csv` | ≥6000B 四个小节；`refs.csv` ≥25 条真实文献，可解析标识（arXiv/DOI）≥80% |
| P2 | 方法与可验证性 | 立准 | `02_method.md` | ≥2500B，含【假设】【自变量】【控制变量】【指标与阈值】【判定规则】，自变量只准 1 个 |
| P3 | 实验与结果 | 薪火 | `03_results.md` | ≥1800B，含【命令】【原始输出】【数字表】，数字不许改写 |
| P4 | 正文写作 | 观澜 | `04_paper.md` 或 `.tex` | ≥9000B，八个小节齐全；只做文体转换，不许新增 P1–P3 没支撑的判断 |
| P5 | 引用与合规审计 | 执衡 | `05_audit.md` | ≥900B，含【引用核验】【素材与版权】【AI 生成标注】【数据可得性】；解析失败的引用要删 |
| P6 | 排版与投稿包 | 松间 | `06_manuscript.docx` + `06_cover_letter.md` | docx 存在；cover letter 含【投稿去向】【一句话贡献】【声明】 |

用法（团队自己跑，不需要等老板）：

```powershell
python paper_pipeline.py status                      # 这篇论文到第几段、卡在哪
python paper_pipeline.py init --slug <slug> --title "<题目>"
python paper_pipeline.py gate --slug <slug> --stage P2
python paper_pipeline.py dispatch                    # 把第一个没过门禁的段派给对口人
```

已授权能力对应关系：P1 用 `doubao-academic-researcher`（双轴证据分级、引用核验，编造引用一律不用）；
P4 用 `doubao-academic-polish` 的 `paper-write-zh` / `paper-write-en`；P6 用 `doubao-journal-format` + `word`/`pdf`；
题录检索用 `seed_scholar_search`。学术线每天日会材料里自动带「N/7 段过门禁、卡在哪一段」，不得空转。

## 写作与设计技能库（`team/skills/`，`skills_lib.py` 注入）

老板 2026-12-26 给了写作类 Skill 榜单（humanizer 66k、Humanizer-zh 22k、stop-slop 18.7k、nuwa-skill 37.8k 等），要求
「安装上给他们使用」。已经 clone 到 `team/skills/`，并做了三件让它真被用到的事：

| 技能 | 用途 | 什么时候用 |
|---|---|---|
| `academic-humanizer` | 学术专用去 AI 味：保留学术语气、每个结论绑证据、保留全部数字与引用 | P4 成稿后、P5 审计前（**论文一律以它为准**） |
| `Humanizer-zh` / `qu-ai-wei` / `stop-slop-zh` | 中文去 AI 味三套规则（空话/排比/名词化/抽象主语） | 中文稿、对外文案、README、汇报 |
| `humanizer` / `stop-slop` | 英文去 AI 味 | 英文稿、投稿信 |
| `nuwa-skill` | 蒸馏人物思维（心智模型 / 决策启发式 / 表达 DNA） | 固定龙女口吻、写角色台词与人格设定 |
| `superdesign-skill` | 前端/UI：先定审美方向再出页面，避免模板化界面 | 设计线出页面与原型 |

机制（不是把文件丢那儿就完事）：`skills_lib.py` 按任务标题与 detail 匹配技能，把「技能路径 + 用法 + 方法论要点」
以 ≤2.2KB 预算注入派单简报（`skills_injected` 事件可核）；成员必须 `read` 全文照做，交付时在 result 写明
「用了哪个技能、改前改后差异各 3 条」，没写视为未使用。`skills_lib.py status / match "<任务>" / index` 可随时自查，
索引在 `team/skills/INDEX.md`；升级进对应目录 `git pull`。

### 2026-12-26 追加（老板直接传了压缩包）

新装 2 个仓库、4 个技能；同名重复的一律没装（省得注入里出现两份同样的规则）：

| 新技能 | 用途 | 触发场景 |
|---|---|---|
| `humanizer-ru` | 俄语去 AI 味：去套话与翻译腔，保留原意 | 俄语客户邮件、Avito 商品文案、俄文文档 |
| `workflow-producer`（writing-agent） | 写作工作流编排：选题→素材→结构→成稿→校对，按平台产出多步流程 | 公众号长文、脚本、分镜、多步写作 |
| `style-modeler`（writing-agent） | 文风建模：从句长/用词/结构提炼可复用文风卡 | 要统一口吻、仿写、语气一致 |
| `web-article-extractor`（writing-agent） | 网页正文抽取成可引用素材卡 | 给链接让我取材、写稿前抓正文 |

跳过（重复，不装）：`humanizer-4.0.0`（已有 humanizer）、`Humanizer-zh-main`（已有）、`writing-agent-0.11.0` / `writing-agent-1.0.0`（已有 main 最新版）。
`writing-agent` 里同一套技能有 3 份副本（`.claude/skills`、`claude-runtime/`、`plugins/`），扫描时按名字只留第一份。

### 2026-12-26 修正：自主覆盖率的真实口径（推翻之前一句口误）

之前对老板说过「自主目标一周内每人至少轮到一次」——**这句不成立**，引擎里只有三条闸门：①手上没有在跑的活 ②名下积压 ≤1 件 ③近 7 天没拿过自主任务，同时满足才发一条，且每轮最多 2 条。实测 29 人里 **19 人积压 >1，永远轮不到**。数字是我说的，不是代码保证的。

现在的做法（代码有落点，不新增任务、不推高积压）：

- 闲人（doing=0 且积压 ≤1）→ 发一条「自主｜本周自选目标」，空白模板，目标/验收口径由他自己写。
- 忙人（积压 >1）→ **不发新活**，改为在他最老的一条 pending 前贴一次「【自主裁决·本周一次】」：保留 / 合并 / 砍掉由他定，砍了就在 board 置 `cancelled` 并写一句理由，并要求一句「我为什么先做这件」。每人 7 天内最多一次，每轮最多 4 人。
- 覆盖率指标改为：在岗人 7 天内至少有 ①`自主｜` 自选目标 或 ②带 `triage_prompted` 的裁决要求，二者都算。核算看 `proactive.py status` / journal 的 `triage_prompted`。

硬规矩：凡对老板说「每人每周至少 X」这类承诺，必须先在引擎里找到对应判断，找不到就不许说。排期规则本身由治理层定、不报老板，但**承诺必须是能验的**。

### 2026-12-26 02:20 治理层决策记录（老板「你们自己决定下」）

四条，都是我们自己的判断，理由和落点一起写：

| 决定 | 具体 | 为什么 |
|---|---|---|
| ①并发 8 → 2 | `forever.py --batch 8 --min-pending 6` 改成 `--batch 2 --min-pending 2`，orchestrator 单实例 PID 随重启刷新 | 8 单/轮 = 8 个模型调用同时在跑，16GB 机器顶不住；降并发是最直接的一刀 |
| ②本机在册 29 人封顶 | `orchestrator.py` 里 HR 自动扩编加容量闸门 `len(CFG["members"]) < 29`，招聘阈值 5 → 8 | 机器上限已到，再招人只会更卡；扩编必须先上云。这条随时可解除 |
| ③07:00 用睡眠不用关机 | 保持 S3 睡眠 + 09:00 唤醒定时器（`AmikaWake-0900` 已 armed） | 关机后 9:00 自动开机靠 BIOS RTC + 自动登录，链条上任何一环断掉就是整个上午团队停摆；睡眠 2 小时耗电可忽略但唤醒必达 |
| ④上云先做「搬得走」 | 派 T505 给长庚：`export_to_cloud.py` 出 cloud_bundle.tar.gz + manifest（sha256/文件数/字节）+ 迁移后要改的路径清单 | 直接迁云要买机器和迁移验证，今晚做不完；先把运行集打成可搬的包，迁的时候是执行而不是重构 |

DeepSeek 无头浏览器**不动**：那 1.2GB 是免费主通道的载体，为了省内存把它改成用完即关，通道一挂全队降级到付费 API，反而更贵。

## 2026-12-26 治理层决策：上云/搬家线**冻结**（老板指令「暂时不搬家」）
- 结论：团队继续跑在 Windows 笔记本（Lenovo 81V4，batch 2 / 29 人封顶），不向国内 RD450X(PVE) 迁移。
- 冻结范围：`ops/rd450x/self_migrate.py` 与 `PVE.md` 保留为**预案**，不执行、不派生新任务；T506（执行搬家）**不创建**。
- 保留一条：T505（长庚：team 目录可打成一包）继续做，但口径改为**异地备份**——笔记本万一坏了，有这个包能在别处重建；不是搬家前置。
- 省电提示已给老板：PVE 那台机器长期待机 110–140W，不用就关机，靠 IMM 远程开机即可。
- 恢复条件：老板明确说"开始搬家"并给出 PVE 的 SSH 通道（Tailscale 地址 + 用户 + 密钥），才解冻。
