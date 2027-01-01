# DUTY-20270102-tingyun｜停云岗位探针巡检（git_dirty）

## 一、结论

本轮 **git_dirty 探针未执行，结果标记为「未验证」，不得记为 PASS 或 FAIL**。原因是本任务末段【纯模型推理服务】明确要求只做一次推理、不要写 shell 等工具标签，这与 L1 的“必须执行本轮探针并贴真实输出”直接冲突。本轮按末段更具体的单次推理约束交付，不伪造命令输出，也不引用历史 DUTY 报告。

本报告只使用调度器注入的静态文件快照作为证据。仓库清洁度、六个仓库当前是否可访问、规范探针脚本是否已部署到 `team/probes/git_dirty.py`，均属 **未验证**。

## 二、岗位使命与检查范围

### 岗位使命

把复杂 Agent 过程做成清楚、可操作、可恢复的界面，并用小样本验证可用性。巡检不通过清理工作区来“制造 PASS”，也不把仓库不干净直接推断为前端缺陷。

### 本轮岗位技能：多模态前端

来源口径：L1 任务正文给出的岗位技能要求，对应 `S20 多模态大模型`。

- 方法要求：图文、语音、数字人状态共用一套状态源；加载、断连时有降级；不出现图文或口型不同步。
- 检查标准：状态切换无冲突；网络或模型失败时有可用降级。
- 与 git_dirty 的关系：探针只能发现工作区改动，不能证明多模态状态一致。若探针之后返回脏文件，前端排查应优先查看改动是否同时触碰界面状态、音频/字幕/表情事件源或断连降级逻辑，不能只根据文件名判断风险。

### 探针检查范围

探针静态源码中的固定列表，出处为注入快照 `git_dirty.py` L17–L24：

1. `D:\AmikaNG`
2. `D:\AmikaRepos\AmikaCore`
3. `D:\AmikaRepos\AmikaQinglong`
4. `D:\AmikaRepos\AmikaTeam`
5. `D:\AmikaRepos\AmikaAssistant`
6. `D:\AmikaRepos\AmikaDSH`

该范围同时包含主库与五个拆分仓，符合本轮仓库拆分口径；本轮不以 `D:\AmikaNG` 无法访问作为预设阻塞。

## 三、证据

### E1：探针真实运行输出

- 状态：**未验证，未取得**。
- 本轮真实输出：无。
- 原因：单次推理约束禁止发起工具调用；因此没有本轮 shell 输出、退出码或 JSON 结果可贴。
- 证据等级：A（证据为任务文本中的明确执行限制及本轮未产生运行输出这一事实，不是对仓库状态的断言）。

### E2：探针判定口径（静态代码快照）

文件快照路径：

`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`

静态代码事实：

- L27–L40：`check(repo)` 执行 `git -C <repo> status --porcelain`。
- L32：单次 subprocess 超时写为 `timeout=60`。
- L35：OSError 或超时时返回 `pass: False` 并记录 `error`。
- L36：只把非空输出行计入 `dirty`。
- L37–L39：git 返回码非零时返回 `pass: False`，不静默通过。
- L40：只有返回码为零且 `dirty` 为空时才返回 `pass: True`。
- L47：依次检查 `REPOS` 中的全部仓库。
- L58–L59：任一仓失败即返回退出码 1；全部通过才返回 0。

证据等级：A（仅证明所贴快照的代码口径，不证明该文件当前位于规范路径或已被运行）。

### E3：岗位技能与任务命令入口（静态资料）

- 注入快照：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`。
- 该文件 docstring 给出的命令入口包括 `python role_skills.py show <id>`，用于查看单人完整技能卡。
- L1 指定本轮应在 `team` 目录执行 `python role_skills.py show tingyun`。
- 本轮未取得该命令的真实终端输出；本报告的技能内容以 L1 已直接给出的“多模态前端”方法、步骤、验收口径为准，不声称已重新运行 CLI。

证据等级：A（文件存在与静态内容）；CLI 本轮输出为未验证。

## 四、问题清单与改进点

### P1｜本轮核心验收证据缺失：没有 git_dirty 真实输出

- 类型：已确认的本轮执行事实。
- 证据：E1；本轮无探针 stdout、stderr、退出码或 JSON。
- 影响：无法判断六个仓库中哪些清洁、哪些有未提交改动，也不能把任何仓写成 PASS/FAIL。
- 最小改进行动：在允许执行命令的下一轮，先运行原探针并原样保存输出；同时直接运行六个 `git -C ... status --porcelain` 作为交叉核对。若脚本路径不存在，再使用本报告 E2 所指快照副本，但仍须保留实际执行路径。

### P2｜快照文件位置与脚本自身用法说明不一致

- 类型：静态事实已确认；是否影响规范入口待核实。
- 证据：
  - 注入快照实际路径位于 `team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`。
  - 同一文件 L5–L6 的用法说明却写为 `python team/probes/git_dirty.py` 和 `python team/probes/git_dirty.py --json`。
- 推断：如果规范路径 `team/probes/git_dirty.py` 不存在，按 docstring 执行会直接失败；但本轮未列目录，**不能断言规范路径不存在**。
- 最小改进行动：先检查 `team/probes/git_dirty.py` 是否存在并比较内容；确认后只把探针部署到规范位置，不改动各仓库业务代码，也不删除 outbox 中的审计快照。

### P3｜探针只检查 porcelain 输出，未显式核验 Git 根目录身份

- 类型：基于静态代码的改进点，属于推断，不是已发生的故障。
- 证据：`git_dirty.py` L30–L32 只调用 `git -C <repo> status --porcelain`；L27–L40 没有 `git rev-parse --show-toplevel` 或等价根目录核验。
- 影响推断：当路径存在但不是预期仓库、或目录归属与预期不一致时，仅靠当前字段不容易在结果中直接看出“实际检查的是哪个 Git 根目录”。正常非 Git 路径通常会通过非零返回码暴露，因此这里不定性为现行误判。
- 最小改进行动：后续版本在 `check()` 中增加一次 `git -C <repo> rev-parse --show-toplevel`，把解析后的根目录写入 JSON；根目录核验失败时维持 `pass: False`，不改变当前退出码语义。

## 五、立即可执行的下一步动作

以下命令供具备执行条件的下一轮原样运行；本报告不把这些命令写成已执行：

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest

& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" team\role_skills.py show tingyun

Test-Path team\probes\git_dirty.py

& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" team\probes\git_dirty.py --json
$probeExit = $LASTEXITCODE

git -C D:\AmikaNG status --porcelain
git -C D:\AmikaRepos\AmikaCore status --porcelain
git -C D:\AmikaRepos\AmikaQinglong status --porcelain
git -C D:\AmikaRepos\AmikaTeam status --porcelain
git -C D:\AmikaRepos\AmikaAssistant status --porcelain
git -C D:\AmikaRepos\AmikaDSH status --porcelain

"git_dirty_exit=$probeExit"
