# DUTY-20270102-gewu：格物岗位探针巡检（git_dirty）

## 结论

本轮不能判定六仓清洁度为 PASS，也不能判定为 FAIL：探针未在本轮真实执行，结果一律为**未验证·待执行**。

原因是指令冲突：L1 前段要求执行 `git_dirty`、使用 shell 取证并贴真实输出；L1 后段「纯模型推理服务」明确限定「只做一次推理」「不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签」「直接一次给出最终交付」。本轮按后段约束一次交付，**不伪造探针输出，不用历史 DUTY 报告或长期记忆充当本轮证据**。

已基于调度器提供的源码快照完成静态检查，得到 3 项可定位的改进点。其中第 1 项是明确的退出码边界缺陷，其余两项是探针范围与科研可复现性口径的改进点；均未声称已在仓库执行验证。

## 岗位使命

按 L1 注入的岗位技能口径：

> 把科研课题立得可证伪、基线复现得住、实验条件记得全、迁移评估有边界。

本轮轮岗重点为「科研台账与实验条件」：

- 每次实验登记版本、数据、超参、算力、结果、结论与失败样例。
- 验收标准为「台账可检索；实验能复现；失败也有记录」。
- 来源：L1 任务文本及其中列出的《模型引擎平台设计》《大规模语言模型：从理论到实践》方法来源说明。
- 岗位技能卡命令接口在源码快照中有明确依据：`team/role_skills.py` 第 14–19 行列出 `all`、`show <id>`、`prompt`、`selftest`、`audit`、`write`；第 32 行显示技能卡默认输出目录由 `AMIKA_ROLE_SKILL_DIR` 控制，否则为 `D:\AmikaNG\memory\team\role_skills`。
- 本轮未真实运行 `python role_skills.py show gewu`，因此未声称拿到该命令的真实 stdout；`gewu` 的静态条目也不在所贴前 11000 字内，标为**未验证**。

## 检查范围

按 2026-12-28 仓库拆分口径，职责取证优先级如下：

1. 青龙模型仓：`D:\AmikaRepos\AmikaQinglong`，模型与训练相关源码优先在这里核对。
2. 公共核心仓：`D:\AmikaRepos\AmikaCore`，公共核心逻辑在这里核对。
3. 其他拆分仓：
   - `D:\AmikaRepos\AmikaTeam`
   - `D:\AmikaRepos\AmikaAssistant`
   - `D:\AmikaRepos\AmikaDSH`
4. `D:\AmikaNG`：主库、总入口、兼容层、运行数据与文档目录，不再作为唯一源码仓，也不能以「无法访问 `D:\AmikaNG`」作为阻塞。

探针快照实际硬编码检查的六仓见：

`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py` 第 17–24 行：

- `D:\AmikaNG`
- `D:\AmikaRepos\AmikaCore`
- `D:\AmikaRepos\AmikaQinglong`
- `D:\AmikaRepos\AmikaTeam`
- `D:\AmikaRepos\AmikaAssistant`
- `D:\AmikaRepos\AmikaDSH`

注意：上述探针源码快照来自 `team/outbox/...`，正式路径 `team/probes/git_dirty.py` 是否存在、内容是否一致，本轮**未验证**。

## 证据

### E1. 本轮 `git_dirty` 探针输出

**状态：未验证·待执行。**

本轮没有可贴的真实 stdout/stderr/退出码，故不填写六仓 PASS/FAIL，也不把 `dirty=[]` 当成清洁证明。原因是探针的 `pass=False` 同时可能对应工作区非空或命令执行失败，二者必须区分。

快照中的真实判定逻辑：

- `check()` 位于上述 `git_dirty.py` 第 27–41 行。
- 第 30–33 行执行 `git -C <repo> status --porcelain`，超时为 60 秒。
- 第 34–35 行把 `OSError`、超时记录为 `pass=False` 和 `error`。
- 第 36–40 行把非零退出码记录为 `pass=False`，并把 stderr 或 `exit=<code>` 写入 `error`。
- 第 41 行只有在返回码为 0 时，才用 `not lines` 判定 `pass`。
- 非 JSON 输出格式见第 52–58 行：`[PASS] <repo>` 或 `[FAIL] <repo>`，随后打印 `error:` 和 `dirty:` 行。
- 正常路径退出码见第 60 行：所有仓 `pass=True` 时返回 0，否则返回 1。

下轮有执行权时应原样保存以下命令的真实输出：

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest
$py = 'C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'
New-Item -ItemType Directory -Force -Path experiments\ledger | Out-Null

& $py team\role_skills.py show gewu 2>&1 |
  Tee-Object -FilePath experiments\ledger\20270102-gewu-role-skills.txt
"role_skills_exit=$LASTEXITCODE" |
  Tee-Object -FilePath experiments\ledger\20270102-gewu-role-skills.exit.txt

$probe = 'team\probes\git_dirty.py'
if (-not (Test-Path $probe)) {
  $probe = 'team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py'
}
"probe_path=$probe"
& $py $probe --json 2>&1 |
  Tee-Object -FilePath experiments\ledger\20270102-git-dirty.json
"git_dirty_exit=$LASTEXITCODE" |
  Tee-Object -FilePath experiments\ledger\20270102-git-dirty.exit.txt
