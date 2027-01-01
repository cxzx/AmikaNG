# DUTY-20270102-shiqu｜git_dirty 探针与升级迁移岗位巡检

## 1. 结论

- 本轮交付的是**基于调度器注入源码快照的静态诊断**，不是六仓工作区实测报告。
- `git_dirty` 源码只验证各仓 `git status --porcelain` 是否为空，不能验证本轮岗位重点「升级保留用户配置/数据、迁移幂等、失败回滚后可启动」。即使探针六仓全 PASS，也只能得出工作区清洁结论，不能推出升级迁移验收通过。
- 本轮按要求提供落盘文件，但不伪造探针输出。以下项目前均为**未验证**：`python role_skills.py show shiqu` 的原始 stdout、六个仓的 porcelain 输出、探针退出码、各仓 HEAD 哈希、迁移重复执行结果、回滚后启动结果。
- 本轮未修改探针或迁移代码。原因：当前证据只覆盖静态源码，尚无真实运行基线；新增 `--repo`、HEAD 哈希等行为应先配测试再改，避免无基线改动。

## 2. 岗位使命与检查标准

### 岗位使命

让安装包在干净机器上一次装成、可升级、可卸载、可验证。（出处：本轮任务注入的石渠岗位技能卡。）

### 本轮轮岗重点

「升级迁移与回滚」：升级保留用户配置/数据并备份，迁移脚本幂等，失败恢复旧版。检查标准为：

1. 重复执行迁移不损坏数据；
2. 回滚后可启动。

建议检查链为「备份 → 迁移 → 验证数据 → 失败回滚 → 记录版本」。本轮任务同时要求 `git_dirty` 探针，因此本报告把**工作区清洁检查**与**升级迁移验收**分开陈述，不混为一个 PASS。

### 技能卡命令出处

注入的 `team/role_skills.py` 快照 L14–L19 列出 CLI 用法，其中 L15 为 `python role_skills.py show <id>`；据此，L1 指定的命令形式 `python role_skills.py show shiqu` 与快照接口一致。该命令本轮**未实跑**，其完整输出仍标未验证。

## 3. 检查范围与证据边界

### 3.1 检查范围

探针快照声明检查以下六仓（快照 `git_dirty.py` L17–L24）：

- `D:\AmikaNG`
- `D:\AmikaRepos\AmikaCore`
- `D:\AmikaRepos\AmikaQinglong`
- `D:\AmikaRepos\AmikaTeam`
- `D:\AmikaRepos\AmikaAssistant`
- `D:\AmikaRepos\AmikaDSH`

与石渠交付职责直接相关的重点仓优先看 `AmikaAssistant`（龙女助手）及 `AmikaNG`（主库/兼容层与运行数据、文档目录）；其余仓的工作区状态会受全量探针的汇总退出码影响。这里的职责映射只用于排查看顺序，不推定各仓具体打包脚本位置。

### 3.2 本轮证据清单

| 证据 | 路径/出处 | 证据性质 | 状态 |
|---|---|---|---|
| 探针完整源码 | `C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py`，L1–L61 | 调度器注入原文 | 已读快照；未执行 |
| 技能卡 CLI 源码片段 | `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，L1–L20 及任务注入前文 | 调度器注入原文 | 已读快照；未执行 |
| 石渠岗位技能卡文本 | 本轮任务注入内容 | 注入上下文 | 已读；非 shell 输出 |
| `git_dirty` 真实 stdout/stderr/退出码 | 本轮无运行回贴 | 缺失运行证据 | 未验证 |
| 六仓 HEAD 哈希与 porcelain | 本轮无运行回贴 | 缺失运行证据 | 未验证 |
| 升级迁移/回滚实现与测试 | 本轮未注入相关文件，未做仓库检索 | 证据不足 | 未验证 |

**探针来源风险（待核实）：**本轮注入的 `git_dirty.py` 位于另一任务的 `team\outbox\DUTY_20270101_tanyuan_r1\...` 快照路径，而文件 docstring 给出的正式用法是 `python team/probes/git_dirty.py`（快照 L4–L6）。正式路径是否存在、正式文件与快照是否逐字节一致，本轮均未验证。后续不得仅因文件名相同就默认两者相同，应比较 SHA-256。

## 4. 本轮探针真实输出

**未验证。**

本轮同时收到「必须执行探针并贴真实输出」与末段「纯模型推理服务：不要写 `[[read:]]`/`[[shell:]]` 等工具标签，只做一次推理并直接交付」的约束。为完成上次缺失的文件落盘并遵守不伪造输出的硬线，本报告一次交付静态诊断；没有实际 stdout 就不编造 JSON、`PASS`/`FAIL` 或退出码。

以下命令是**待执行的复现命令，不是本轮已执行命令**：

~~~powershell
$ErrorActionPreference = 'Continue'
$py = 'C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'
$root = 'C:\Users\Terry\DoubaoWork\AmikaTest'
$probeSnapshot = 'C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_tanyuan_r1\team\probes\git_dirty.py'

Set-Location "$root\team"
& $py .\role_skills.py show shiqu
Write-Output "ROLE_SKILLS_EXIT=$LASTEXITCODE"

Set-Location $root
Write-Output '=== CANONICAL PROBE PATH ==='
Test-Path .\team\probes\git_dirty.py
Write-Output '=== SHA256 ==='
Get-FileHash -Algorithm SHA256 $probeSnapshot
if (Test-Path .\team\probes\git_dirty.py) {
    Get-FileHash -Algorithm SHA256 .\team\probes\git_dirty.py
    & $py .\team\probes\git_dirty.py
    Write-Output "GIT_DIRTY_TEXT_EXIT=$LASTEXITCODE"
    & $py .\team\probes\git_dirty.py --json
    Write-Output "GIT_DIRTY_JSON_EXIT=$LASTEXITCODE"
} else {
    Write-Output '正式探针路径不存在；仅记录快照哈希，不把快照执行结果冒充正式探针结果。'
}

foreach ($repo in @(
    'D:\AmikaNG',
    'D:\AmikaRepos\AmikaCore',
    'D:\AmikaRepos\AmikaQinglong',
    'D:\AmikaRepos\AmikaTeam',
    'D:\AmikaRepos\AmikaAssistant',
    'D:\AmikaRepos\AmikaDSH'
)) {
    Write-Output "=== $repo ==="
    git -C $repo rev-parse HEAD
    Write-Output "HEAD_EXIT=$LASTEXITCODE"
    git -C $repo status --porcelain
    Write-Output "PORCELAIN_EXIT=$LASTEXITCODE"
}
~~~

## 5. 问题清单

### P1｜工作区清洁被单独看时，不能证明升级迁移技能达标

- **位置：**探针快照 docstring L8；`check()` L29–L40，尤其 L30 `["git", "-C", repo, "status", "--porcelain"]` 与 L40 返回字段。
- **事实：**通过条件只包含 porcelain 是否非空（L8、L35、L40）；返回结构只有 `repo`、`pass`、`dirty`、`error`（L39–L40），没有配置备份、迁移幂等、数据完整性或回滚启动结果。
- **影响（推断）：**若巡检结论把探针 PASS 写成「升级迁移与回滚能力正常」，就超出了该探针的证据范围。
- **最小改进：**立即在报告口径上将 `git_dirty` 固定命名为「工作区清洁子项」，不命名为岗位能力总分；升级迁移能力另附真实演练证据，至少包括两次迁移前后的数据计数/哈希、故障注入点、备份路径、回滚版本和回滚后启动命令结果。当前这些演练结果均为**未验证**。

### P2｜探针结果没有绑定 HEAD 哈希，清洁结论难以对应到可回滚版本

- **位置：**探针快照 L29–L40 与 L47–L58。
- **事实：**L29–L32 只调用 `git status --porcelain`；L39–L40 返回结果不含 `HEAD`；`--json`（L47–L48）同样只序列化这些字段。源码注释和 docstring 均只承诺 porcelain 清洁口径（L4–L8）。
- **影响（推断）：**同一组 PASS/FAIL 输出不能仅凭文本判断是在哪个提交上取得，也不足以作为升级前版本锚点；`porcelain` 为空也不代表目录内没有不受 Git 跟踪的忽略文件或外部运行数据，不能由此推导用户数据已备份。
- **最小改进（代码建议，本轮未实施）：**在 `check()` 中增加只读 `git rev-parse HEAD`，结果字段增加 `head` 与 `returncode`；失败时也保留已取得的字段。配套测试用临时 Git 仓库覆盖清洁、脏工作区、非 Git 目录三种公开行为，再断言 JSON 字段，不测试私有实现。

### P3｜固定全量六仓与统一退出码，不能按职责选择目标仓

- **位置：**探针快照 L17–L24 的固定 `REPOS`；L46 `results = [check(r) for r in REPOS]`；L58 `return 0 if all(r["pass"] for r in results) else 1`。
- **事实：**探针没有仓库筛选参数；`--json` 只改变输出格式（L43–L48）。任一个固定仓失败都会使最终退出码为 1（L57–L58 注释与代码）。
- **影响（推断）：**当石渠只按职责检查 `AmikaAssistant` 或 `AmikaNG` 时，其他仓的脏文件会使总退出码失败；这本身不是误判，但会把「目标仓状态」和「全量仓状态」混在一个退出码里。
- **最小改进（代码建议，本轮未实施）：**保留默认六仓行为以兼容现有调用，新增可重复 `--repo` 参数并在 `REPOS` 白名单内校验，输出和退出码只汇总选中仓；JSON 同时保留 `scope` 字段说明是全量还是子集。测试覆盖「默认范围不变」「只选一个仓时不受其他仓影响」「非法仓名非零退出」。这些测试本轮未写、未跑。

## 6. 立即能执行的最小改进行动

### 行动 A：只读取证，不改仓库代码（现在即可执行）

1. 执行第 4 节 PowerShell 命令。
2. 将完整 stdout/stderr 与 `ROLE_SKILLS_EXIT`、`GIT_DIRTY_TEXT_EXIT`、`GIT_DIRTY_JSON_EXIT`、`HEAD`、`PORCELAIN_EXIT` 原样追加到本报告下一修订版，替换「未验证」段落。
3. 若正式探针与快照 SHA-256 不同，以正式路径运行结果为本轮 `git_dirty` 结果，同时保留快照差异事实。
4. 对 `dirty` 非空的仓，只列文件状态，不执行 `git checkout`、`git clean`、`git reset` 等清理或回退命令，避免破坏他人未提交工作。

### 行动 B：升级迁移的最小真实演练（待定位实现后执行）

当前尚未取证迁移脚本和启动入口，因此不编造命令或文件名。下一步先用只读检索定位：

~~~powershell
Set-Location D:\AmikaRepos\AmikaAssistant
git grep -n -I -E "migrate|migration|rollback|backup|升级|迁移|回滚|备份"
git grep -n -I -E "entry_points|console_scripts|\[project\.scripts\]"

Set-Location D:\AmikaNG
git grep -n -I -E "migrate|migration|rollback|backup|升级|迁移|回滚|备份" -- installer amika_ng tests
~~~

定位后只在临时用户数据副本上演练，顺序为：

1. 记录原始配置/数据文件 SHA-256 与记录数，制作升级前备份；
2. 在临时副本执行一次迁移并记录版本；
3. 在同一临时副本重复执行迁移，验证配置仍保留、记录数和哈希符合预期、无重复写入；
4. 在受控故障点制造迁移失败，验证旧版恢复；
5. 用仓库真实启动入口做回滚后启动检查；
6. 保存命令、退出码、日志路径、输入/备份/回滚版本哈希。未经真实运行前，这些验收项全部保持「未验证」。

### 代码改动建议的后续验收

若后续实施 P2/P3，先交付针对 `check()`/`main()` 公开 CLI 行为的测试，再改 `team/probes/git_dirty.py`；探针正式路径和测试文件路径需先用 `Test-Path` 核实。使用规定解释器运行：

~~~powershell
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests -k git_dirty -q
~~~

上述测试目前**未执行**，文件名仅作待核实建议，不宣称仓库已存在对应测试。

## 7. 风险

- **误判风险：**将探针 PASS 外推为升级迁移能力 PASS，会掩盖配置未备份、迁移非幂等或回滚后不能启动。
- **误清理风险：**探针报告的 dirty 文件可能属于同事正在进行的工作，本巡检不得自动清理或回滚。
- **证据来源风险：**当前探针源码来自历史任务 outbox 快照，正式探针的一致性与可执行性尚未核实。
- **改动回滚风险：**直接修改探针默认退出范围会改变其他调用方预期，因此建议保留默认六仓行为，仅新增显式筛选参数并配测试。
- **无高风险操作：**本报告与所附待执行命令均为读操作；没有删除数据、付费、对外发布或修改仓库历史。

## 8. 自检结果

| 自检项 | 结果 |
|---|---|
| 本轮产生 `file:` 围栏，文档含完整正文 | 是 |
| 包含岗位使命、检查范围、证据、问题清单、下一步动作、自检结果 | 是 |
| 问题是否指到具体路径与行号/源码字段 | 是，均基于注入快照；未编造未读文件行号 |
| 是否复制历史 DUTY 巡检报告充当证据 | 否 |
| 是否伪造探针 stdout、退出码、HEAD 或六仓清洁状态 | 否；全部明确标未验证 |
| 是否区分已实测/推断/未验证 | 是：已读快照不等于已执行；影响与改进预期标为推断；运行与演练结果标未验证 |
| 数字是否有出处 | 六仓列表见快照 L17–L24；60 秒超时见 L31（仅源码配置值，未实测超时行为）；不报告任何实测通过比例或样本指标 |
| 是否给出可复现命令 | 是，见第 4、6 节；命令均标为待执行，未声称已跑 |
| 是否修改安装/迁移逻辑或删除数据 | 否，本轮只交付诊断文档 |
| 证据等级自评 | A 级仅限「已注入源码快照的静态内容与行号」；探针运行、迁移验收、回滚启动证据等级不足，明确未验证 |
