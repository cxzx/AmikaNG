# 薪火岗位探针巡检：board_health

任务：`DUTY-20270102-xinhui-r2`

## 岗位使命

以可复现的实验脚手架、冻结配置、环境快照和失败样本台账完成论文复现实验。结果不一致时，按数据、实现、超参、环境、评测五类归因，记录条件、失败样本和可复现命令。

本轮重点：偏差归因与复现台账。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能：实验复现脚手架、对照与消融设计、训练稳定性与显存优化、偏差归因与复现台账
- 本轮探针：`board_health`
- 探针参数：无
- 探针脚本：`C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py`
- 仓库职责：
  - 公共核心：`D:\AmikaRepos\AmikaCore`
  - 青龙模型：`D:\AmikaRepos\AmikaQinglong`
  - 团队模型：`D:\AmikaRepos\AmikaTeam`
  - 龙女助手：`D:\AmikaRepos\AmikaAssistant`
  - DSH：`D:\AmikaRepos\AmikaDSH`
  - 主库兼容层：`D:\AmikaNG`

## 结论

**本轮未取得可用的实时 `board_health` 输出。**运行环境拒绝执行职责技能卡命令和探针命令，因此不宣称看板健康、不宣称存在或不存在过期条目。

已实测：

- 技能卡和探针命令的执行均被宿主拦截：
  `Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or try an alternative that does not require this permission.`
- 注入快照中确认探针脚本只读取 `team/board`、`team/data`、`team` 下的 JSON 文件。
- 注入快照中确认认领超过 `24 * 3600` 秒即 24 小时视为过期。

推断：

- 看板条目若使用 ISO 字符串时间字段而非数字时间戳，探针可能漏判过期条目。
- 看板条目若在同一文件中重复出现，过期文件名可能重复出现在 `stale_files` 中。

未验证：

- 本轮实时条目数。
- 本轮过期条目数。
- 本轮过期文件清名。
- 技能卡在可执行环境中的实时输出。
- 当前看板 JSON 文件是否存在、是否可解析。

## 证据

### 岗位技能口径

岗位技能卡要求：

- 结果不一致按数据、实现、超参、环境、评测五类归因。
- 台账记录条件与失败样本。
- 偏差必须有可验证原因。
- 台账必须能让第三人接手复现。

证据等级：A，来自注入的技能卡快照；实时技能卡命令未执行成功。

### 探针静态证据

探针脚本主逻辑：

- 候选目录：脚本第 19 行附近的 `CANDIDATE_DIRS`
- 过期阈值：脚本第 20 行附近的 `24 * 3600`
- 条目判定：脚本第 36 行附近，条目含 `kind`、`scope` 或 `title` 即计入
- 时间判定：脚本第 46 行附近，仅接受 `int` 或 `float` 类型时间戳
- 返回结构：脚本第 49-55 行附近固定包含 `probe`、`ok`、`entries`、`stale`、`stale_files`、`checked_at`

真实探针输出：未取得。

禁止将静态脚本、历史巡检报告或推断值作为本轮探针输出。

## 问题清单

| 编号 | 状态 | 问题 | 证据 | 风险 |
|---|---|---|---|---|
| P1 | 已实测阻塞 | 当前宿主拒绝实时角色技能和探针执行 | 两次及以上命令均返回真实 `Permission denied` 原文 | 不能验收看板状态或本轮岗位技能卡 |
| P2 | 推断，未验证 | `_summary()` 固定返回 `ok: true`，不区分无条目、解析失败和正常看板 | `C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py`，第 49-55 行附近 | 调用方可能把“探针运行正常”误读成“看板健康” |
| P3 | 推断，未验证 | 时间字段只接受数字时间戳；ISO 8601 等字符串不会触发过期判定；重复条目可能重复计入过期文件名 | `C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py`，第 46 行附近和第 47-48 行附近 | 看板会漏报过期项或重复报告同一文件 |

## 下一步动作

1. 在交互授权会话中运行：
   `python C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show xinhui`
2. 在交互授权会话中运行：
   `python C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py`
3. 保存实时 stdout 原文和本机退出码，不引用历史报告。
4. 若实时输出存在条目或过期项，按以下口径建立复现台账：
   - 数据：数据划分、输入文件、数据版本和校验值
   - 实现：提交号、脚本路径、配置 diff 和依赖版本
   - 超参：批大小、学习率、种子、步数和容差
   - 环境：Python、驱动、CUDA、硬件和环境变量
   - 评测：冻结集版本、指标口径、样本数和置信区间
5. 对探针结果进行单变量复现；失败样本保存输入、期望值、实际值、日志路径和复现命令。
6. 最小改进：将探针的 `stale` 口径改为文件去重计数，并明确区分：
   - `ok=true`：探针本身成功
   - `healthy=true`：看板确有条目且无过期项
   - `entries=0`：当前没有可判定条目
   以上改动须回归测试解析正常 JSON、ISO 时间、无效时间、重复条目和空目录。

## 风险与阻塞

- 风险：当前无法区分看板健康、看板为空和看板未被成功读取。
- 阻塞：宿主未提供交互授权。
- 非阻塞：主库 `D:\AmikaNG` 是否可访问，不影响本轮拆分仓与当前可读快照的调查范围。

## 自检结果

- 岗位使命：已写明。
- 检查范围：已按拆分仓职责记录。
- 证据：实时探针无结果时已如实标记为未验证；静态证据只用于解释脚本口径，不充当本轮输出。
- 问题清单：仅列出静态可验证问题和明确标注的推断。
- 下一步动作：可直接执行，含角色技能卡和探针命令。
- 结论、证据、推断与未验证状态已分开。
- 未引用或复制历史 DUTY 巡检报告充当证据。
- 未伪造实时 JSON、条目数、过期数或行号。
- 未核实实时数字，所有本轮实时指标均标记为未验证。
