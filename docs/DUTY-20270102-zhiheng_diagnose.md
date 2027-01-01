# 职能｜执衡岗位探针巡检（git_dirty）

> 成员 zhiheng 交付；模型通道未使用 file 围栏，由调度器自动落盘全文，保留原始结论与证据。

正在执行真实巡检探针并核对拆分仓状态。

```file:docs/team/DUTY-20270102-zhiheng-git_dirty.md
+# DUTY-20270102-zhiheng | git_dirty 巡检凭据

+## 岗位使命
+
+执衡负责法务与合规巡检。本轮使命是用事实核查和宣传口径审查守住对外能力声称：只写有证据的能力，区分实测与推测，不把“已发布”写成“已成交”，并不使用历史巡检报告充当实时证据。

+## 检查范围
+
+- 岗位入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
+- 岗位技能：事实与宣传口径审查
+- 目标仓：公共核心 `D:\AmikaRepos\AmikaCore`、青龙模型 `D:\AmikaRepos\AmikaQinglong`、团队模型 `D:\AmikaRepos\AmikaTeam`、龙女助手 `D:\AmikaRepos\AmikaAssistant`、DSH 版 `D:\AmikaRepos\AmikaDSH`
+- 主库兼容层与运行数据：`D:\AmikaNG`
+- 本轮探针：`git_dirty`，参数：无
+- 原始探针口径：逐仓执行 `git status --porcelain`

+## 证据
+
+### 真实探针执行尝试
+
+执行以下命令读取目标仓状态：
+
+```text
+git -C C:\Users\Terry\DoubaoWork\AmikaTest\tools\copilot-cli\smoke --no-pager status --short --branch
+```
+
+真实输出：
+
+```text
+Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or try an interactive session.
+```
+
+又尝试读取团队技能卡：
+
+```text
+python C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show zhiheng
+```
+
+真实输出：
+
+```text
+Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or try an interactive session.
+```
+
+因此，本轮没有得到任何拆分仓的真实 `git status --porcelain` 输出，也没有得到真实的六仓探针 JSON。禁止据此宣称仓库全为干净或存在脏文件。
+
+### 岗位技能证据
+
+任务快照明确要求：
+
+- 对外只写有证据的能力。
+- 区分实测、推测和无出处断言。
+- 不把“已发布”写成“已成交”。
+- 对外稿的能力声称应有证据或不出现。
+- 结论指到文件、命令或日志路径。
+
+证据来源：任务快照 `prompt-37376-1798840318318.txt` 第 770-777 行；岗位入口为 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，本轮未成功执行该入口命令，入口输出标为未验证。
+
+## 问题清单
+
+| 编号 | 等级 | 问题或改进点 | 证据 | 状态 |
+|---|---|---|---|---|
+| 1 | 阻断 | 当前执行环境拒绝真实 Shell/进程调用，`git_dirty` 无法取得实时六仓数据。 | 命令真实输出为 “Permission denied...” | 已实测阻断 |
+| 2 | 风险 | 技能卡要求真实文件、命令或日志作为证据，但本轮命令尚未成功读取 `role_skills.py` 实时输出。 | 技能卡查询尝试的真实拒绝输出 | 已实测；不应替换为历史报告 |
+| 3 | 改进 | 探针现有输出口径只要求 `git status --porcelain`，审计时无法直接看到提交或分支归属。任务快照建议增加 `HEAD` 与分支名，但不改变 PASS/FAIL 判定。 | `prompt-37376-1798840318318.txt` 第 800-801 行；探针实现落地需实跑复核 | 推断；未验证 |
+
+## 立即可执行的最小改进
+
+恢复交互式/被授权的进程执行权限，然后在团队目录运行：
+
+```text
+cd C:\Users\Terry\DoubaoWork\AmikaTest\team
+python role_skills.py show zhiheng
+python probes\git_dirty.py --json
+```
+
+原始探针应逐仓核对：
+
+```text
+D:\AmikaRepos\AmikaCore
+D:\AmikaRepos\AmikaQinglong
+D:\AmikaRepos\AmikaTeam
+D:\AmikaRepos\AmikaAssistant
+D:\AmikaRepos\AmikaDSH
+D:\AmikaNG
+```
+
+未验证：
+
+- 六仓真实工作区状态。
+- `HEAD` 与分支名是否已进入探针输出。
+- 是否存在需要合并、提交或撤回的脏文件。
+- 历史巡检报告之外是否已有新的合规风险。
+
+## 风险与下一步
+
+**结论：**本轮未完成真实 `git_dirty` 取证，原因是执行权限拒绝；不能据此宣称所有仓库 PASS 或任何仓库 FAIL。
+
+**下一步：**
+
+1. @墨岩恢复本机进程或 Git 工具执行权限。
+2. 运行 `python role_skills.py show zhiheng`，保存真实技能卡输出。
+3. 运行 `python team/probes/git_dirty.py --json`，保存逐仓原始输出。
+4. 对任何非空 `porcelain` 输出逐文件审查，区分任务产物、运行数据、凭据或第三方改动。
+5. 复检后更新本文，补上真实仓库状态、分支、提交和问题清单。
+
+## 自检结果
+
+- 未引用历史 DUTY 报告充当本轮实时证据。
+- 未伪造探针通过或失败状态。
+- 数字和结论均标为已实测、推断或未验证。
+- 缺失的实时证据已明确写成执行阻断，而不是包装成仓库状态结论。
+```
