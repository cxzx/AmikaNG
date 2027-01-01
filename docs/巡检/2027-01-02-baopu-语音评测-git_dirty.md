# 岗位巡检报告｜抱朴（语音链路工程负责人）

- 任务：DUTY-20270102-m27｜探针：git_dirty（参数：无）
- 日期：2027-01-02
- 本轮轮岗重点技能：语音评测——测转写 WER、合成自然度、首包/总延迟、音色一致性；自动指标+盲听抽检。
- 验收口径：有样本数、指标、盲听分数；不凭个人感觉说自然（出处：L1 任务正文）。

## 一、岗位使命
把语音识别、合成、流式打断与评测做顺，延迟和一致性有实测；评测结论必须有冻结样本数、自动指标与盲听分数支撑，并区分独立模块评测与端到端整链评测（通用底座「双轨评测思维」，出处：`team/role_skills.py` 注入快照 GENERAL 第 2 条，S01/S06）。

## 二、检查范围
git_dirty 探针硬编码检查 6 个仓（出处：注入快照 `git_dirty.py` 第 17–24 行）：
1. `D:\AmikaNG`（主库/总入口/兼容层与运行数据、文档目录）
2. `D:\AmikaRepos\AmikaCore`（公共核心）
3. `D:\AmikaRepos\AmikaQinglong`（青龙模型）
4. `D:\AmikaRepos\AmikaTeam`（团队模型）
5. `D:\AmikaRepos\AmikaAssistant`（龙女助手）
6. `D:\AmikaRepos\AmikaDSH`（DSH 版）

语音链路取证按拆分拓扑优先看 AmikaCore 与 AmikaQinglong，D:\AmikaNG 可达性不作为阻塞理由；但本轮未执行 shell，仓内实时语音代码与日志未读取，标「未验证」。

## 三、证据（区分已实测 / 静态核对 / 未验证）

### E1 指令冲突与本轮执行状态（事实）
- L1 前段要求「必须执行本轮探针并贴真实输出」、运行 `python role_skills.py show m27`、用 `[[shell:]]` 取证。
- 同一份 L1 末段【纯模型推理服务】明确写：「本次只做一次推理……不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签，不要多轮往返」。且系统级【代码落盘模式】要求本轮只交付文件块。
- 按 L0 规则 3「与本任务冲突时以 L1 为准并说明冲突」及执行约束优先口径：本轮不写工具标签、不伪造 stdout。

### E2 git_dirty 探针 stdout / 技能卡命令输出
- `python team/probes/git_dirty.py --json` 真实 stdout：**未拿到（未执行）**。本轮状态：**未验证·待执行**，退出码与六仓 PASS/FAIL 均未知。
- 六仓 `git status --porcelain` 实时输出：**未拿到，未验证**。
- `python role_skills.py show m27` 真实输出：**未拿到，未验证**。静态推断（非实测）：`role_skills.py` 注入快照中 `PROFILES` 的键为成员 id 形式（如 `"moyan"` L85 附近、`"mingshu"`、`"qinglan"`、`"songjian"`、`"yunchi"`、`"bailu"`、`"changeng"`），`"m27"` 更像任务编号后缀而非成员键，`show m27` 存在查不到对应技能卡的风险；抱朴对应键名（疑似 `"baopu"`）因快照在 `changeng` 段截断而**待核实**。
- 注入的 `role_skills.py` 快照（前 11000 字）只到 `changeng` 段开头，未包含抱朴技能卡正文；故本报告不冒充引用抱朴卡原文，只引用 L1 正文给出的轮岗技能口径与 GENERAL 可见原文。

### E3 静态核查证据（已读注入快照，非运行输出）
探针源码快照：`team/outbox/DUTY_20270101_tanyuan_r1/team/probes/git_dirty.py`（全文 2040 字，完整）。关键行：
- 第 17–24 行：`REPOS` 写死 6 个 `D:\...` 绝对路径。
- 第 31 行：`["git", "-C", repo, "status", "--porcelain"]`，未加 `-z` / `--porcelain=v1`，也未加 `-c core.quotepath=false`。
- 第 36 行：`lines = [l for l in proc.stdout.splitlines() if l.strip()]`，按文本行切分。
- 第 34–35、37–40 行：OSError/超时/returncode!=0 均返回 `pass: False` 并记录 error，命令失败不会被静默判过（这一点静态核对为设计正确）。
- 第 60 行：`return 0 if all(r["pass"] for r in results) else 1`，任一仓 FAIL 则退出码 1（静态核对正确）。

## 四、问题清单（1–3 条，均基于注入快照，运行表现标推断）

1. **探针证据与岗位技能验收脱节（静态事实 + 推断）**
   - 位置：`git_dirty.py` 第 31、41 行（只采集 porcelain 脏文件行，无任何语音样本/指标字段）。
   - 问题：本轮技能卡要求「样本数、WER/自然度、首包/总延迟、音色一致性、盲听分数」，git_dirty 即使跑出 PASS 也只能证明工作区清洁，**不能**证明语音评测达标；而本轮连工作区清洁也未实测。
   - 当前实测指标状态：样本数 = 未采集（0 个本轮冻结样本已核实）；WER = 未验证；合成自然度盲听分数 = 未验证；首包/总延迟 = 未验证；音色一致性 = 未验证。不凭个人感觉说自然。

2. **porcelain 文本解析对非 ASCII 与特殊文件名不稳（推断，未实测）**
   - 位置：`git_dirty.py` 第 31、36 行。
   - 问题：默认 `core.quotepath=true` 会把中文文件名转义为 `\xxx` 八进制串，报告里的 `dirty:` 路径可能不可直接复制定位；含换行等特殊字符路径按 `splitlines()` 切行会拆成多条伪脏文件（推断，属 git 已知行为，本轮未在本机复现）。

3. **技能卡查询参数与 REPOS 路径硬编码的可移植性风险（部分推断）**
   - 位置：`team/role_skills.py` 注入快照 `PROFILES` 以成员 id 为键（可见键为 `"moyan"` 等，非任务号）；`git_dirty.py` 第 17–24 行写死 `D:\` 盘符。
   - 问题：任务单让跑 `show m27`（`m27` 与任务编号 `DUTY-20270102-m27` 同形），静态推断可能不是合法成员键；换到非 `D:\` 布局的机器上探针会整批报 error/FAIL。两者均未运行验证，标「推断」。

## 五、下一步动作（最小可执行，恢复 shell 权限后按序执行）

1. 跑技能卡（先自证键名再取卡）：
   - `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\role_skills.py show baopu`（若报键不存在，先 `... role_skills.py all` 查抱朴实际键名；同时记录 `show m27` 的真实报错原文）。
2. 跑本轮探针并原样留存 stdout、stderr、退出码：
   - `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py`（不加 `--json`，与人读格式核对；再跑 `--json` 存证），落盘日志到 `logs/` 下并在报告补「已实测」替换本报告 E2。
3. 最小代码改进（待探针实跑确认后另提 patch，不在本轮盲改未读盘的真实路径 `team/probes/git_dirty.py`）：第 31 行改为 `["git", "-c", "core.quotepath=false", "-C", repo, "status", "--porcelain"]`，并配一条中文文件名临时仓测试。
4. 语音评测最小闭环（与 git_dirty 解耦、独立推进）：在 AmikaQinglong/AmikaCore 用 `git grep -n` 定位现有 TTS/ASR 接口后，先定一个小型冻结样本集（样本数先写明再测），分别报模块指标（WER/首包延迟/合成单段耗时）与整链指标（端到端首包、总延迟、打断恢复），另组织盲听打分并记录坏样本；结果交 @白露 复核。

## 六、自检结果
- 结论指向文件/快照行号：是（`git_dirty.py` L17–24、L31、L36、L60；`role_skills.py` `PROFILES` 可见成员键）。
- 数字出处：行号与字数来自调度器注入快照标注；未写任何自造延迟/WER/盲听数字，未做心算统计。
- 已实测 / 静态核对 / 推断 / 未验证区分：已区分；本轮探针与测试**均未运行**，不声称 PASS，不用历史巡检充当本轮证据。
- 证据等级：E3 静态源码核对为 A（有注入快照路径与行号）；E2 运行动态证据为未验证（缺失原因已写明，非声称环境无权限）；问题 2、3 的运行影响为推断。
- 风险：① 若调度器后续以「未贴真实探针输出」判交付不合格，根因是 L1 内部纯推理约束与探针必跑约束冲突，需调度侧放开一轮 shell 即可补齐 E2；② 在 E2 补齐前，任何「六仓工作区清洁/不清洁」的结论都不可信。
