# DUTY-20270102-tingyun｜停云岗位探针巡检（git_dirty）

## 0. 结论与指令冲突说明

- **本轮结论：git_dirty 探针未执行，6 个仓库工作区清洁度均为「未验证」，本轮巡检不得记为 PASS，也不据此判 FAIL。**
- **指令冲突**：L1 前段要求「必须执行本轮探针并贴真实输出」并使用 `[[read:]]` / `[[shell:]]` 取证；L1 末段【纯模型推理服务】又明确要求「本次只做一次推理」「不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签」。按 L0 规则 3（冲突以 L1 为准）及 L1 内部更靠后、更具体的单次纯推理约束，本轮不发出工具标签、不伪造 stdout、不引用历史 DUTY 报告充当本轮证据。
- 下文证据仅来自本轮调度器注入的只读源码快照与任务正文。已执行验证的项目为 **0 项**；静态核对发现的探针实现/口径问题见「问题清单」。

## 1. 岗位使命

- **岗位使命**：把复杂 Agent 过程做成清楚、可操作、可恢复的界面，并用小样本验证可用性。
- **本轮轮岗重点技能：多模态前端**（出处：L1 任务正文；`role_skills.py` 来源编号 S20「多模态大模型」见注入快照 `SOURCES` 表）：
  - 方法要求：图文、语音、数字人状态共用一套状态源，加载/断连时有降级，不出现图文/口型不同步。
  - 检查标准：状态切换无冲突；网络/模型失败时有可用降级。
- **技能卡命令核验状态**：L1 要求运行 `python role_skills.py show tingyun`。本轮受单次纯推理约束未执行；注入的 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 仅给出前 11000 字（未含 `tingyun` 的 `PROFILES` 条目），故完整技能卡 CLI 输出标为 **未验证**，不凭记忆补写。

## 2. 检查范围

### 2.1 git_dirty 探针检查范围（6 个固定仓库）

出处：注入快照 `C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py` L17–L24：

1. `D:\AmikaNG`（主库/总入口/兼容层与运行数据、文档目录）
2. `D:\AmikaRepos\AmikaCore`（公共核心）
3. `D:\AmikaRepos\AmikaQinglong`（青龙模型）
4. `D:\AmikaRepos\AmikaTeam`（团队模型）
5. `D:\AmikaRepos\AmikaAssistant`（龙女助手）
6. `D:\AmikaRepos\AmikaDSH`（DSH 版）

判定口径（同文件 L27–L41、L59–L60）：
- 执行 `git -C <repo> status --porcelain`（L31），`timeout=60`（L32）。
- 非空行列表为空则 `pass=True`，非空则 `pass=False` 并逐条打印 `dirty:`（L36、L41、L57–L58）。
- `returncode != 0` 或 `OSError` / `TimeoutExpired` 均返回 `pass=False` 并记录 `error`（L34–L35、L37–L40）。
- 任一仓不通过则进程退出码为 1，否则为 0（L60）。

### 2.2 岗位关联范围与边界

- `git_dirty` 只回答「工作区是否有未提交/未跟踪变更」，**不能直接回答**多模态前端的状态源唯一性、加载/断连降级、图文与口型同步是否达标。
- 前端/多模态相关取证应优先看 `D:\AmikaRepos\AmikaAssistant`（龙女助手）、`D:\AmikaRepos\AmikaDSH`（`client.js` 等入口）及 `D:\AmikaNG` 主库兼容层/面板资源；本轮因未执行检索，具体前端状态机文件路径标为 **待核实**，不臆造文件名与行号。

## 3. 证据

### 3.1 本轮探针命令与真实输出状态

规范命令原文（对应探针 docstring L5–L6 与 L1 参数「无」）：

```text
python team/probes/git_dirty.py
python team/probes/git_dirty.py --json
