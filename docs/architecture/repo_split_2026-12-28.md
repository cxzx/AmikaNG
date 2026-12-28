# 四库拆分说明（2026-12-28）

## 目标与边界

按用户要求，把 AmikaNG 中混在一起的团队、自研超模、龙女助手拆成独立仓库，再加一个共享 core 库；现有 `AmikaNG` 保留为总入口/兼容层，旧启动器、绝对路径与运行环境继续可用。

| 仓库 | 源码边界 | 不负责 |
| --- | --- | --- |
| `AmikaCore`（共享） | 路径与配置（`AMIKA_HOME` / `AMIKA_REPOS_HOME` / `AMIKA_SUPERMODEL_URL`）、端到端协议 `ChainRequest/ChainResponse/ChatMessage`、`SuperModelClient`（`/v1/health` `/v1/status` `/v1/chat`） | 模型、团队、UI |
| `AmikaSuperModel`（自研超模） | 原 `amika_ng/selfmodel` 全部文件；独立 `amika_supermodel` 服务/CLI：`status` `ask` `serve --port 5810` | 不接第三方模型兜底、不出人格 |
| `AmikaTeam`（团队超级大模型） | 原 `team/` 全部文件（29 人花名册、技能矩阵、看板/收件箱脚本等）；独立 `amika_team`：`TeamSuperModel` 选成员 → 逐人调超模 → 主席汇总 | 不直接调第三方通道 |
| `AmikaAssistant`（龙女助手） | 端到端链 `AssistantChain` + 25 个 UI/表达/语音/视觉模块与 `expression/` 子包 | 不读权重，只经 `SuperModelClient` 调超模 |
| `AmikaNG`（总入口/兼容） | CLI、网关、学术/文献、训练脚本、安装器、运行数据等未迁移部分 | 不再保存 team/selfmodel/助手源码副本 |

## 主库兼容机制

1. `amika_ng/__init__.py` 在导入早期把 `AMIKA_REPOS_HOME`（默认 `D:\AmikaRepos`）下 `AmikaCore`、`AmikaSuperModel`、`AmikaTeam`、`AmikaAssistant` 插入 `sys.path`，并用 `pkgutil.extend_path` 合并 `amika_ng` namespace。
2. `D:\AmikaNG\team` 与 `D:\AmikaNG\amika_ng\selfmodel` 改为 Junction，分别指向 `AmikaTeam\team`、`AmikaSuperModel\amika_ng\selfmodel`；主库 `.gitignore` 忽略这两个目录，源码只在新库维护。
3. 原 24 个助手模块改为主库兼容 shim（`sys.modules[__name__] = importlib.import_module("amika_assistant.<name>")`）；`amika_ng/expression/` 为包 shim，同时导出原协议与 `state_machine`。
4. 运行时数据（`D:\AmikaNG\data`、安装目录、`AmikaTest` 运行副本）不迁移；助手库资源路径通过 `amika_core.paths.asset_dir()` / `AMIKA_ASSET_DIR` 指回 `D:\AmikaNG\amika_ng\assets`。

## 端到端链

```
用户输入 → AmikaAssistant.AssistantChain.respond(ChainRequest)
        → 可选 memory_recall
        → AmikaCore.SuperModelClient.chat → AmikaSuperModel POST /v1/chat
        → 情绪极性 + ExpressionMachine 事件（text_token/emotion/viseme/action/expression）
        → ChainResponse（reply / expression / events / trace_id / latency）
```

团队超级大模型：`AmikaTeam.TeamSuperModel.ask(task)` 读 `team/roster.json` 29 人 → 按关键词+负责人加分选成员 → 每个成员带角色提示调用 `SuperModelClient.chat` → 主席（CTO/总负责人优先）汇总 → 返回 `trace_id/answer/participants/error`。

## 运行与测试

```powershell
# 四库单测
$env:PYTHONPATH="D:\AmikaRepos\AmikaCore;D:\AmikaRepos\AmikaSuperModel;D:\AmikaRepos\AmikaTeam;D:\AmikaRepos\AmikaAssistant;D:\AmikaNG"
python -m pytest D:\AmikaRepos\AmikaCore\tests D:\AmikaRepos\AmikaSuperModel\tests D:\AmikaRepos\AmikaTeam\tests D:\AmikaRepos\AmikaAssistant\tests -q

# 启动超模服务（默认 127.0.0.1:5810）
python -m amika_supermodel serve --port 5810
# 团队超级大模型
python -m amika_team status
python -m amika_team ask "为龙女助手补一个语音打断测试"
# 龙女助手端到端链
python -m amika_assistant health
python -m amika_assistant ask "你好，龙女"
```

## 环境变量

- `AMIKA_REPOS_HOME`：四库根目录，默认 `D:\AmikaRepos`。
- `AMIKA_SUPERMODEL_URL`：超模服务地址，默认 `http://127.0.0.1:5810`。
- `AMIKA_HOME`：AmikaNG 主目录，默认按本机 `D:\AmikaNG`。
- `AMIKA_ASSET_DIR`：助手资源目录，默认指回主库 `amika_ng/assets`。
