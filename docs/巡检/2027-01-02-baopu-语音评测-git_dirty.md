# 岗位巡检报告｜抱朴（语音链路工程负责人）

- 任务：DUTY-20270102-m27｜探针：git_dirty（参数：无）
- 日期：2027-01-02
- 本轮轮岗重点技能：语音评测——测转写 WER、合成自然度、首包/总延迟、音色一致性；自动指标 + 盲听抽检。
- 验收口径：有样本数、指标、盲听分数；不凭个人感觉说自然。

## 一、岗位使命

把语音识别、合成、流式打断与评测做顺，延迟和一致性有实测；评测结论必须有冻结样本数、自动指标与盲听分数支撑，并区分独立模块评测与端到端整链评测。

## 二、检查范围

按 2026-12-28 拆分拓扑与探针配置，git_dirty 覆盖范围为主库与 5 个拆分仓（出处：注入探针源码第 2、17–24 行）：

1. `D:\AmikaNG`（主库/总入口/兼容层与运行数据、文档目录）
2. `D:\AmikaRepos\AmikaCore`（公共核心）
3. `D:\AmikaRepos\AmikaQinglong`（青龙模型）
4. `D:\AmikaRepos\AmikaTeam`（团队模型）
5. `D:\AmikaRepos\AmikaAssistant`（龙女助手）
6. `D:\AmikaRepos\AmikaDSH`（DSH 版）

语音链路源码优先在 `AmikaCore`、`AmikaQinglong` 核查；`D:\AmikaNG` 可达性不作为阻塞理由。

## 三、证据

### 3.1 执行状态与冲突说明（未验证项不写成实测）

本轮 L1 内同时存在两组约束：

- 「必须执行本轮探针并贴真实输出」「你有 shell 权限」；
- 末段「【纯模型推理服务】……不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签……直接一次给出最终交付」。

按纯模型推理单轮约束执行，本轮未发起 shell。因此：

- `git_dirty` 探针真实运行输出：**未验证·待执行**。
- `python role_skills.py show m27` 真实运行输出：**未验证·待执行**。注入的 `role_skills.py` 快照仅前 11000 字，`PROFILES` 是否支持键 `m27`（还是使用人名键）**待核实**；下文岗位技能依据采用任务已注入的抱朴技能卡文本。
- 六仓当前工作区清洁/脏污状态：**未验证**。不对仓库健康下 PASS 结论，也不引用 2027-01-01 历史巡检报告充当本轮证据。

待执行命令（本轮未运行，仅供下一轮或人工复现）：

```bat
cd /d C:\Users\Terry\DoubaoWork\AmikaTest
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py --json
cd /d C:\Users\Terry\DoubaoWork\AmikaTest\team
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe role_skills.py show m27
