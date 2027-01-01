# 岗位巡检报告｜抱朴（音频数据与标注 / board_health）

- 任务：DUTY-20270102-m27-r2
- 本轮轮岗重点技能：音频数据与标注——统一采样率/声道/降噪/静音切分/转写与情绪标注，删除隐私片段。
- 验收标准：数据格式统一、标注可复查、隐私已去除。
- 证据边界：本轮只取得调度器注入的只读源码快照；按任务末段「纯模型推理服务」约束，未发出 `[[shell:]]`、`[[read:]]` 等工具标签。因此下文的「静态核对」指直接核对注入源码，不代表已在仓库运行或已检查真实数据。

## 一、岗位使命

把语音识别、合成、流式打断与评测做顺，让延迟和音色一致性有实测依据。本轮落到「音频数据与标注」子技能：保证训练、评测音频的采样率、声道等格式统一，切分与转写/情绪标注可复查，隐私片段在入库前去除，并保留可追溯的版本与处理记录。

通用底座同时要求事实分型、独立评测与端到端评测分开、规划后再行动并复盘。岗位技能出处为任务注入的岗位技能卡文本；`team/role_skills.py` 中 `PROFILES` 的完整 m27 条目未包含在已贴出的前 11000 字内，故 m27 源码行号标「待核实」。

## 二、检查范围

1. 本轮指定探针 `board_health`（参数：无）。
   - 注入快照路径：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`。
   - 注意：这是 `outbox` 下的快照副本，不是已核实的仓库正式路径 `team/probes/board_health.py`。两者是否一致：**未验证**。
2. 岗位技能定义：
   - 注入快照：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，已提供前 11000 字；包含 `GENERAL` 四项通用底座与 `SOURCES` S01–S29。
   - 指定命令：`python role_skills.py show m27`（要求在 `team` 目录运行），本轮**未执行，输出未验证**。
3. 音频数据与标注资产：
   - 本轮未获得任何具体音频语料目录、manifest、转写文件、情绪标注文件或隐私删除日志的路径。
   - 因而数据格式统一率、标注可复查率、隐私去除率、样本数均为**未验证**，不能以看板健康探针代替音频数据检查。
4. 仓库拓扑：
   - 按 L1 给定口径，代码分布在 `D:\AmikaRepos\AmikaCore`、`AmikaQinglong`、`AmikaTeam`、`AmikaAssistant`、`AmikaDSH`，`D:\AmikaNG` 为主库/总入口/兼容层与运行数据、文档目录。
   - 上述拆分仓中的音频数据与标注实现本轮未读取，不能臆测其路径或实现质量。

## 三、探针与岗位技能证据

### 3.1 本轮探针真实输出

**未验证（未执行，无 stdout 可贴）**。按纯模型推理约束，本轮不能运行以下命令，故不编造 JSON：

```text
cd C:\Users\Terry\DoubaoWork\AmikaTest
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team/probes/board_health.py
