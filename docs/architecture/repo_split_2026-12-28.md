# 四库拆分与青龙/团队双模型说明（2026-12-28）

## 目标与边界

按用户要求，把 AmikaNG 中混在一起的团队、模型、龙女助手拆成独立仓库，再加一个共享 core 库；现有 `AmikaNG` 保留为总入口/兼容层。随后用户明确：**超模更名为青龙模型**，是独立多模态模型，可像第三方模型一样部署在云端和本地；**龙女助手只支持与青龙模型端到端（青龙云端部署）**；**团队模型也是独立多模态模型**，可云端/本地部署，模型结构跟公司架构一样并支持与人类员工协作；**青龙与团队互不支持接入**。

| 仓库 | 源码边界 | 不负责 / 约束 |
| --- | --- | --- |
| `AmikaCore`（共享） | 路径（`AMIKA_HOME` / `AMIKA_REPOS_HOME` / `AMIKA_QINGLONG_URL` / `AMIKA_QINGLONG_CLOUD_URL` / `AMIKA_TEAM_MODEL_STORE`）、端到端协议 `ChainRequest/ChainResponse/ChatMessage`、`QinglongClient`（旧名 `SuperModelClient` 兼容别名）、`QinglongClient` 默认 OpenAI 兼容 `/v1/chat/completions`（404/405 回退 `/v1/chat`） | 模型、团队、UI |
| `AmikaQinglong`（青龙模型，原 `AmikaSuperModel`） | 原 `amika_ng/selfmodel` 全部文件；独立 `qinglong_model` 服务/CLI（`service=qinglong-model`、`model=qinglong`、端口默认 5810、`--mode local\|cloud`）；多模态 text/image/audio；`GET /v1/health` `/v1/status` `/v1/models`、`POST /v1/chat` `/v1/chat/completions` | 不接第三方模型兜底、不出人格；拒绝 `team-model`（青龙与团队模型互不支持接入） |
| `AmikaTeam`（团队模型） | 原 `team/` 全部文件（29 人花名册、技能矩阵、看板/收件箱脚本等）；独立 `amika_team`：`TeamModel` 公司架构 MoE（CEO→部门负责人→岗位专家）+ 岗位专家提案 + CEO 汇总 + 人类员工协作；独立服务/CLI（`service=team-model`、`model=team-model`、端口默认 5820、`--mode local\|cloud`）；自有权重 `data/team_model/team_model.npz` | 不调第三方通道；代码不导入/不调用青龙客户端；拒绝 `qinglong*` |
| `AmikaAssistant`（龙女助手） | 端到端链 `AssistantChain` + 25 个 UI/表达/语音/视觉模块与 `expression/` 子包 | 不读权重；只经 `QinglongClient` 调青龙模型**云端部署**（校验 `health.service=qinglong-model` 且 `deploy_mode=cloud`），拒绝 team-model/local；图片/音频按 OpenAI parts 透传 |
| `AmikaNG`（总入口/兼容） | CLI、网关、学术/文献、训练脚本、安装器、运行数据等未迁移部分 | 不再保存 team/selfmodel/助手源码副本 |
| `AmikaDSH`（DSH 版） | DSH NEXT 侧栏青龙研发组面板插件、5800 网关看护插件、最新 DSH profile 配置快照（含 `amika` 5800 与 `team` 5820 两个 provider） | 不重复保存主库/团队/青龙/助手源码 |

## 主库兼容机制

1. `amika_ng/__init__.py` 在导入早期把 `AMIKA_REPOS_HOME`（默认 `D:\AmikaRepos`）下 `AmikaCore`、`AmikaQinglong`、`AmikaTeam`、`AmikaAssistant` 插入 `sys.path`（`AmikaQinglong` 不存在时回退旧目录 `AmikaSuperModel`），并用 `pkgutil.extend_path` 合并 `amika_ng` namespace。
2. `D:\AmikaNG\team` 与 `D:\AmikaNG\amika_ng\selfmodel` 改为 Junction，分别指向 `AmikaTeam\team`、`AmikaQinglong\amika_ng\selfmodel`；主库 `.gitignore` 忽略这两个目录，源码只在新库维护。
3. 原 24 个助手模块改为主库兼容 shim（`sys.modules[__name__] = importlib.import_module("amika_assistant.<name>")`）；`amika_ng/expression/` 为包 shim，同时导出原协议与 `state_machine`。
4. 运行时数据（`D:\AmikaNG\data`、安装目录、`AmikaTest` 运行副本）不迁移；助手库资源路径通过 `amika_core.paths.asset_dir()` / `AMIKA_ASSET_DIR` 指回 `D:\AmikaNG\amika_ng\assets`。

## 端到端链（龙女助手 → 青龙模型云端）

```
用户输入（文本 / 图片 / 音频）
  → AmikaAssistant.AssistantChain.respond(ChainRequest)
  → 校验 health：service=qinglong-model 且 deploy_mode=cloud
  → 可选 memory_recall
  → AmikaCore.QinglongClient.chat → 青龙模型 POST /v1/chat/completions
  → 情绪极性 + ExpressionMachine 事件（text_token/emotion/viseme/action/expression）
  → ChainResponse（reply / expression / events / trace_id / provider=qinglong-cloud / latency）
```

## 团队模型（独立，公司架构 MoE）

`AmikaTeam.TeamModel.ask(task)` / `POST /v1/chat/completions`：
读 `team/roster.json` 29 人 → `CompanyArchitecture` 按 `reports_to` 生成 CEO（明枢）→ CTO/部门负责人 → 岗位专家的树与层级 → `CompanyMoE`（CEO 门控 → 部门路由 → 岗位专家，使用自有 `team_model.npz` 路由权重）→ 岗位专家提案 → CEO/主席汇总 → 输出 trace。
多模态输入：文本、图片（PNG 尺寸等结构特征）、音频（WAV 时长/采样率/声道/振幅）。
人类员工协作：`human_employees` 自动匹配派单 / `POST /v1/collaboration` register/assign/update/list；人类回传结果并入最终裁决。

**组织架构类型（`amika_team/org.py`）**：支持职能型（U型 `functional`）、直线职能型（`line_functional`）、事业部制（M型 `divisional`）、矩阵型（`matrix` 双线汇报）、扁平化（`flat`）、团队型（`team` 跨职能小队）、网络型（`network` 核心+人类/外部节点）、集团控股型（H型 `holding` 总部+控股子公司）、混合型（`hybrid` 按阶段/部门混合）。阶段预设 `startup/growth/mature/group`；配置持久化 `team_model_org.json`；`GET /v1/org/types`、`GET/POST /v1/org`、`org-types/org-show/org-set` CLI；每次对话输出 `organization` 及事业部/矩阵/小队/网络路由信息。

**成员独立子模型（一人一台电脑）**：团队是本地服务器/云端主模型，29 名成员是独立子模型 `MemberModel`（`service=team-member-model`、`model=team-member-<id>`，默认端口 5831，可 `local`/`cloud`/`travel` 三种部署模式）。`export-member` 导出仅依赖 Python 标准库的自包含包（`member.json`、`serve_member.py`、`start_member.bat/.sh`、`README.md`），可复制到任意成员电脑独立启动并独立完成本岗位工作；主模型通过 `POST /v1/members/deploy` 登记子模型地址，`"distributed": true` 时 HTTP 分布式派单，失败回退本地子模型并记 `fallback_error`。

**云端与员工出差（子模型随行）**：团队主模型支持本地服务器或云端部署（`--mode cloud`）；成员子模型支持随员工出差，在随身电脑或以 `--mode travel --location <地点>` 独立运行。主模型 `POST /v1/members/travel` 登记出差/回归与位置，`POST /v1/members/heartbeat` 更新在线状态；在线出差时 `distributed=true` 直接调度（`source=remote-submodel-travel`），离线出差时任务进入 `member_travel_queue.json`（`source=queued-for-travel`），子模型通过 `GET /v1/members/travel/tasks`、`POST /v1/members/travel/deliver`、`POST /v1/members/travel/complete` 拉取并回传结果；状态文件 `member_travel.json`、`member_travel_queue.json`，CLI 为 `travel-set/travel-list/heartbeat/travel-tasks/travel-deliver/travel-complete`。

**互不支持接入**：团队模型不 import 青龙客户端，传入 `model=qinglong*` 返回「青龙与团队模型互不支持接入」；青龙模型传入 `model=team-model` 同样拒绝。

## 运行与测试

```powershell
# 四库单测
$env:PYTHONPATH="D:\AmikaRepos\AmikaCore;D:\AmikaRepos\AmikaQinglong;D:\AmikaRepos\AmikaTeam;D:\AmikaRepos\AmikaAssistant;D:\AmikaNG"
python -m pytest D:\AmikaRepos\AmikaCore\tests D:\AmikaRepos\AmikaQinglong\tests D:\AmikaRepos\AmikaTeam\tests D:\AmikaRepos\AmikaAssistant\tests -q

# 青龙模型本地/云端（默认 5810）
python -m qinglong_model status
python -m qinglong_model serve --port 5810 --mode local
python -m qinglong_model serve --host 0.0.0.0 --port 5810 --mode cloud

# 团队模型本地/云端（默认 5820）
python -m amika_team status
python -m amika_team structure
python -m amika_team org-types
python -m amika_team org-set --type matrix --stage growth
python -m amika_team serve --port 5820 --mode local
python -m amika_team serve --host 0.0.0.0 --port 5820 --mode cloud

# 成员子模型：导出到成员电脑独立运行（默认 5831）
python -m amika_team export-member moyan --out D:/deploy/moyan
python -m amika_team member-serve moyan --port 5831
python -m amika_team deploy-member moyan --url http://<成员电脑IP>:5831
python -m amika_team ask "评审后端方案" --distributed

# 员工出差：子模型随身电脑独立运行 + 主模型登记/队列
python serve_member.py --host 0.0.0.0 --port 5831 --mode travel --location 喀山
python -m amika_team travel-set moyan --location 喀山 --url http://<出差电脑IP>:5831
python -m amika_team travel-list
python -m amika_team travel-tasks --member moyan --status pending
python -m amika_team travel-deliver moyan
python -m amika_team travel-complete moyan --task-id <id> --reply "已完成出差评审"
python -m amika_team travel-set moyan --return

# 龙女助手（只连青龙云端）
$env:AMIKA_QINGLONG_CLOUD_URL="https://<青龙模型云端地址>"
python -m amika_assistant health
python -m amika_assistant ask "你好，龙女"
```

## 环境变量

- `AMIKA_REPOS_HOME`：四库根目录，默认 `D:\AmikaRepos`。
- `AMIKA_QINGLONG_URL` / `AMIKA_QINGLONG_CLOUD_URL`：青龙模型服务地址；`AMIKA_QINGLONG_API_KEY`：青龙鉴权；`AMIKA_QINGLONG_DEPLOY_MODE`：local/cloud。
- `AMIKA_QINGLONG_STORE`（旧 `AMIKA_SUPERMODEL_STORE`）：青龙模型权重目录，默认 `data/supermodel`（兼容历史权重）。
- `AMIKA_TEAM_MODEL_STORE`：团队模型权重目录，默认 `data/team_model`；`AMIKA_TEAM_DEPLOY_MODE` / `AMIKA_TEAM_API_KEY`：团队模型部署与鉴权。
- `AMIKA_MEMBER_DEPLOY_MODE` / `AMIKA_MEMBER_API_KEY`：成员子模型部署模式（`local`/`cloud`/`travel`）与鉴权。
- `AMIKA_MEMBER_LOCATION` / `AMIKA_MEMBER_TRAVELING`：成员子模型出差地点与出差标记（未显式传参时使用）。
- `AMIKA_HOME`：AmikaNG 主目录，默认 `D:\AmikaNG`。
- `AMIKA_ASSET_DIR`：助手资源目录，默认指回主库 `amika_ng/assets`。
