# 采薇岗位探针巡检报告（git_dirty）

- 任务：DUTY-20270102-caiwei
- 执行人：采薇（招聘与编制专员／HR）
- 本轮轮岗重点：渠道运营与候选人台账
- 证据分级：A＝有注入原文、文件路径或命令输出支撑；B＝有数字但缺原始出处；C＝无出处断言。本报告不把 C 级内容写成结论。

## 一、岗位使命

用可验证的画像、结构化面试和试用目标做招聘，不凭感觉筛人。本轮按「渠道运营与候选人台账」检查：

1. 渠道有来源，记录触达、回复、面试、录用人数，转化率由同一口径的人数计算。
2. 每个候选人有唯一标识、当前状态、最近跟进时间和下次跟进时间，状态变化可追。
3. 渠道成本有出处，能核算单次回复、单次面试和单名录用的成本。
4. 沟通合规、不骚扰；候选人拒绝或退订后停止主动触达。
5. `git_dirty` 只证明所检查仓库的工作区清洁状态，不证明招聘台账达标。

## 二、检查范围与指令冲突

### 2.1 仓库范围

依据注入的 `git_dirty.py` 第 17–24 行，目标列表共 6 个路径：

- `D:\AmikaNG`
- `D:\AmikaRepos\AmikaCore`
- `D:\AmikaRepos\AmikaQinglong`
- `D:\AmikaRepos\AmikaTeam`
- `D:\AmikaRepos\AmikaAssistant`
- `D:\AmikaRepos\AmikaDSH`

上述仓库本轮真实 `git status --porcelain` 结果均为**未验证**；不引用历史 DUTY 报告替代。

### 2.2 本轮未实跑探针的原因

L1 前段要求「必须执行本轮探针并贴真实输出」，但同一 L1 后段【纯模型推理服务】明确要求：

> 本次只做一次推理……不要写 [[read:]]/[[shell:]]/[[grep:]] 等工具标签，不要多轮往返。直接一次给出最终交付。

本报告执行更靠后、更具体的单次推理约束，因此没有写工具标签。结果是：

- 探针命令：`python team/probes/git_dirty.py`（参数无；此路径来自注入文件第 5 行用法说明）
- 本轮退出码：**未验证（未执行）**
- 本轮原始 stdout：**未验证（未执行，故不提供虚构文本）**
- 本轮原始 stderr：**未验证（未执行）**
- `python role_skills.py show caiwei` 在 `team` 目录的真实输出：**未验证（未执行）**

技能依据仅引用任务 L1 已注入的技能要求；不冒充 `role_skills.py show caiwei` 的命令输出。`team/role_skills.py` 注入快照仅到前 11000 字，未包含 `caiwei` 配置段，故不编造其行号。

## 三、证据

### E1．探针实现快照（A 级，限注入快照）

注入文件：

`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`

已核对原文事实：

- 第 5 行说明规范用法路径为 `python team/probes/git_dirty.py`。
- 第 17–24 行硬编码 6 个仓库路径。
- 第 27–41 行 `check(repo)` 执行 `git -C <repo> status --porcelain`；返回字段只有 `repo`、`pass`、`dirty`、`error`。
- 第 36 行以非空行数判断 dirty 列表；第 41 行以列表是否为空决定 `pass`。
- 第 48–50 行 `--json` 直接序列化 `results`，未附加采集时间、命令版本或各仓 HEAD。
- 第 60 行任一仓失败即返回退出码 1；全部通过才返回 0。

**未验证边界**：注入的是 `team/outbox/DUTY_20270101_tanyuan_r1/...` 下的副本，不能仅凭文件名认定它与正式路径 `team/probes/git_dirty.py` 内容相同。

### E2．招聘台账现状（未验证）

本轮只读注入材料没有提供招聘候选人台账、渠道成本台账或跟进日志的原文与路径，因此：

- 当前候选人数及各状态人数：**未验证**。
- 渠道来源、触达／回复／面试／录用转化率：**未验证，不按 0 处理**。
- 各渠道成本及单次转化成本：**未验证**。
- 候选人下次跟进时间、退订或拒绝后的停触记录：**未验证**。

这里的「未验证」不等于「台账不存在」，也不等于「台账合规」。

## 四、问题清单与最小改进

### 问题 1：`git_dirty` 与本轮招聘技能验收口径不一致

- 证据：`git_dirty.py` 第 27–41 行只检查 Git 工作区；而本轮技能验收要求「每个候选人状态可追；渠道成本／转化有数」（L1 任务给定口径）。
- 影响（推断）：即使 6 仓全部 PASS，也不能据此宣称招聘渠道运营达标；反过来，仓库有未提交文件也不直接证明候选人台账失真。
- 立即执行的最小改进：本报告将两类结论分栏，Git 结果只记「未验证」，招聘台账结果同样记「未验证」，不作跨域推断。下一轮先分别取得两类原始证据再评分。

### 问题 2：探针 JSON 缺少复核上下文，且正式脚本与 outbox 副本存在来源歧义

- 证据：`git_dirty.py` 第 35、38–41、49–50 行的结果不含采集时间、Git 版本或 HEAD；注入文件位于 `team/outbox/...`，第 5 行却指向 `team/probes/git_dirty.py`。
- 影响（推断）：只有一份旧 JSON 时，复核者难以判断它对应哪次采集、哪个提交，以及是否来自正式脚本。
- 立即执行的最小改进：下一轮单轮工具调用中先核对正式文件与副本哈希，再运行正式脚本并保存原始 stdout、stderr、退出码；不改探针逻辑，避免扩大变更面。

下一轮待执行命令（以下仅为命令文本，本轮未运行，输出未验证）：

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest
Get-Item team\probes\git_dirty.py
Get-FileHash team\probes\git_dirty.py -Algorithm SHA256
Get-FileHash team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py -Algorithm SHA256
& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" team\probes\git_dirty.py --json
