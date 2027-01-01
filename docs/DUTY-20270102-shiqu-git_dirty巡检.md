# DUTY-20270102-shiqu ｜ 石渠岗位探针巡检（git_dirty）

## 0. 规则冲突与证据口径

- L1 要求：执行 `git_dirty` 探针、贴真实输出，并使用工具核查文件。
- 同一任务后段要求：「纯模型推理服务」「不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签，不要多轮往返」，同时要求直接交付完整 `file:` 围栏。
- 处理：不伪造探针结果，不复制历史 DUTY 巡检报告充当本轮证据；探针命令照实列出，运行结果统一标为 **未验证·待执行**。
- 本轮可用的实测证据仅为调度器注入的文件快照内容。这里的「实测」指已读到快照原文，**不等于本轮已在工作树执行命令**。
- 注入的探针快照路径为：
  `C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`
  它位于 `outbox` 历史任务目录；当前工作树是否另有 `team/probes/git_dirty.py`，本轮 **未验证**。

## 1. 岗位使命与本轮检查标准

岗位使命：让安装包在干净机器上一次装成、可升级、可卸载、可验证。

本轮轮岗技能：升级迁移与回滚。

- 升级保留用户配置/数据并备份。
- 迁移脚本幂等。
- 失败恢复旧版。
- 验收：重复执行迁移不损坏数据；回滚后可启动。

本轮探针与岗位的关系：`git_dirty` 只能辅助判断源码工作区是否适合作为构建、升级或回滚基线，不能证明用户配置已备份、数据迁移幂等或回滚后可启动。工作区清洁也不等于安装包可安全升级。

## 2. 检查范围

探针源码快照中的目标仓清单（`git_dirty.py` 快照 L17–L24）：

1. `D:\AmikaNG`（主库/总入口/兼容层与运行数据、文档目录）
2. `D:\AmikaRepos\AmikaCore`
3. `D:\AmikaRepos\AmikaQinglong`
4. `D:\AmikaRepos\AmikaTeam`
5. `D:\AmikaRepos\AmikaAssistant`
6. `D:\AmikaRepos\AmikaDSH`

探针实际执行逻辑（同快照 L30–L41）：

- 执行 `git -C <repo> status --porcelain`。
- 超时 60 秒；启动异常或超时返回 `pass=False` 和 `error`。
- 返回码非零时返回 `pass=False`，错误取 stderr 或 `exit=<code>`。
- 空行被过滤；非空 porcelain 行放入 `dirty`；无 dirty 行才 `pass=True`。

本轮应执行但因上述纯推理约束未执行的命令：

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\role_skills.py show shiqu
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py
"exit=$LASTEXITCODE"
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py --json
"exit=$LASTEXITCODE"
