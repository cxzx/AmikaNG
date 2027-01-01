# DUTY-20270102-yunchi-r2：board_health 岗位探针巡检

- 岗位：云迟｜研发调度（PMO）
- 任务日期：2027-01-02
- 本轮轮岗重点技能：容量与排期平衡
- 本轮探针：board_health（参数：无）
- 总体结论：**本轮探针未实际执行，board_health 运行结果标为「未验证」，不判 PASS、不判 FAIL，也不引用任何历史 DUTY 报告充当本轮证据。静态核对调度器注入的探针源码快照，发现 3 个可定位的实现/口径问题（见问题清单 P1–P3）。**

## 0. 指令冲突与本轮执行口径

L1 内部存在直接冲突：

1. L1 前段要求「必须执行本轮探针并贴真实输出」，并用 `[[read:]]`/`[[grep:]]`/`[[shell:]]` 取证；
2. 同一 L1 末段【纯模型推理服务】要求「本次只做一次推理」「不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签」「直接一次给出最终交付」。

处理口径：按 L0 规则 3「与本任务冲突时以 L1 为准并说明冲突」以及 L1 内部更靠后、更具体的单次纯推理约束，本轮**不发出工具调用标签、不伪造探针 stdout**。因此：

- 已实测（静态核对）：调度器注入的 `role_skills.py` 片段与 `board_health.py` 全文快照；
- 未验证（未执行）：`role_skills.py show yunchi` 命令输出、`board_health.py` 运行 stdout、真实看板条目数/过期数、当前可用并发/显存/预算余额；
- 本报告不把「未执行」写成「健康」，也不把「无法访问 D:\AmikaNG」当作阻塞理由。仓库范围按 2026-12-28 拆分口径理解：主库/兼容层与文档 `D:\AmikaNG`，加 `D:\AmikaRepos\AmikaCore`、`AmikaQinglong`、`AmikaTeam`、`AmikaAssistant`、`AmikaDSH`。

## 1. 岗位使命与本轮检查标准

出处：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 注入快照中 `PROFILES["yunchi"]`（按注入快照行序约为第 190–214 行，行号基于所贴文本顺序计数，未用工具复核原文件行号）：

- 岗位使命原文：「让任务从想法变成可执行、可跟踪、可验收的排期，卡点不过夜。」
- 本轮重点技能「容量与排期平衡」（来源标注 `S07`、`S08`、`S25`）：
  - 方法原文：「按并发槽、显存/内存、模型限流、人力可用来排，不把希望当容量；预留 20% 缓冲。」
  - 步骤原文：「盘可用并发与额度→估每任务资源→排波次→留缓冲→对超载提前降级。」
  - 检查/验收原文：「排期不超过可用并发与预算；有降级方案。」
  - 通过标准原文：「波次可行、有优先级，超载时有明确降级项。」
- 关联底座技能「进度与阻塞台账」（同文件 `PROFILES["yunchi"]` 第 2 项技能，快照约第 197–202 行）：
  - 验收原文：「每个 blocked 有解封责任人与下一步；超过 24 小时必有升级记录。」

## 2. 检查范围

1. 岗位技能定义：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`（本轮只拿到前 11000 字注入快照，其中完整包含 `yunchi` 段落）。
2. 探针实现：调度器注入的快照文件  
   `C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`（全文 1806 字已贴出）。
   - 注意：该快照位于 `team\outbox\DUTY_20270101_qinglan_r2_r1\` 之下，**主仓正式路径 `team\probes\board_health.py` 是否存在、内容是否与该快照一致，本轮未验证**。
   - 下文引用 `board_health.py` 行号均指这份注入快照。
3. 看板运行数据与容量数据：`team/` 下实际看板落盘文件、并发槽配置、模型限流配置、显存/内存余量、`usage_config.json` 的 `hard_stop_yuan` 实际值，本轮均未读取，全部标「未验证」。
4. 拆分仓口径：board_health 属团队调度/看板域，优先核对主工作区 `team/` 与团队模型仓 `D:\AmikaRepos\AmikaTeam` 的关联；其余四个拆分仓与 `D:\AmikaNG` 的看板目录不在本探针快照的扫描路径内（见 P1），未做运行期盘点。

## 3. 证据

### E1 探针运行输出（未验证）

- 本轮计划但未执行的命令（供下一轮具备 shell 执行轮次时原样执行）：

~~~powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest\team
python role_skills.py show yunchi
Get-ChildItem C:\Users\Terry\DoubaoWork\AmikaTest -Filter board_health.py -Recurse | Select-Object -ExpandProperty FullName
python C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py
~~~

- 本轮 `board_health` stdout：**未拿到（原因：遵守末段【纯模型推理服务】禁止 shell 工具标签的约束）**。
- 上述命令的真实返回码与 JSON 输出：**未验证·待执行**。

### E2 探针源码静态证据（已核对注入快照）

文件：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`

- 第 17–19 行：
  - `HERE = Path(__file__).resolve().parent`
  - `CANDIDATE_DIRS = [HERE.parent / "board", HERE.parent / "data", HERE.parent]`
- 第 20 行：`STALE_SECONDS = 24 * 3600`（注释写明口径来源为「云迟台账规则」）。
- 第 26–33 行：遍历 `CANDIDATE_DIRS`；目录不存在 `if not d.is_dir(): continue`；只匹配 `d.glob("*.json")`；读取或 JSON 解析异常走 `except Exception: continue`。
- 第 36 行：仅按字典是否含 `"kind" in it or "scope" in it or "title" in it` 判定为看板条目，会给原 dict 写入 `_file` 字段（仅内存修改，未发现写盘）。
- 第 47–49 行：`ts = e.get("ts") or e.get("time") or e.get("created")`；仅当 `ts` 是数值且 `now - ts > STALE_SECONDS` 时把 `_file` 放进 `stale`。
- 第 50–57 行返回字段固定为：`probe`、`ok`（第 52 行硬编码 `True`）、`entries`、`stale`、`stale_files`（第 55 行只取前 10 个文件路径）、`checked_at`。

### E3 容量与排期输入数据（未验证）

| 容量维度 | 本轮实测值 | 出处/状态 |
| --- | --- | --- |
| 可用并发槽数 C | 未拿到 | 未读取调度器并发配置，未验证 |
| 显存/内存余量 | 未拿到 | 未执行系统/进程探针，未验证 |
| 模型限流（RPM/并发额度） | 未拿到 | 未读取模型网关限流配置，未验证 |
| 预算与硬停线余额 | 未拿到 | 已知规则提到 `usage_config.json` 的 `hard_stop_yuan`，但具体数值未在快照中出现，标「找不到/未验证」 |
| 当前在跑任务资源占用 | 未拿到 | 未执行只读查询，未验证 |

因此本轮**不能给出「当前排期未超载」的事实结论**；只能给出排期约束规则与待执行的核验命令。

## 4. 问题清单（静态已核对事实与推断分开写）

### P1【高】候选目录锚定脚本自身位置，outbox 副本会扫到隔离目录，且真实看板目录未核验

- 具体位置：`board_health.py` 快照第 17–19 行、第 26–29 行；快照所在路径本身含 `team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\`。
- 事实（A 级，文件+行号）：`HERE.parent` 是脚本所在 `probes` 目录的上一级。若直接运行注入快照这份副本，`HERE.parent` 解析为 `...\team\outbox\DUTY_20270101_qinglan_r2_r1\team`，而不是主工作区 `C:\Users\Terry\DoubaoWork\AmikaTest\team`。
- 事实（A 级）：扫描只使用非递归 `d.glob("*.json")`，子目录内的看板 JSON 不会被读取。
- 推断（需执行验证）：若真实看板条目存放在嵌套子目录、数据库或非上述三个目录中，或有人误跑 outbox 副本，探针会把「没扫到」误报成「entries 很少/为 0」。真实看板权威存储路径目前**未验证**。

### P2【高】`ok` 恒为 True 且静默吞错，「空看板」与「读取失败」不可区分

- 具体位置：`board_health.py` 快照第 27–28 行（目录不存在直接 `continue`）、第 30–33 行（任何读取/解析异常 `except Exception: continue`）、第 52 行（`"ok": True`）。
- 事实（A 级）：无论三个候选目录是否全部缺失、是否所有 JSON 都解析失败，最终 `ok` 都是 `True`，进程 `main()` 也固定 `return 0`（第 60–62 行）。
- 推断（需执行验证）：调度器若只看 `ok` 或退出码判定巡检通过，可能把「探针根本没读到看板」误判为健康；输出缺少 `scanned_dirs`、`missing_dirs`、`read_errors` 等字段，无法审计覆盖范围。

### P3【中】过期口径不看 `ttl`/状态，也不提供阻塞解封与容量排期所需字段

- 具体位置：`board_health.py` 快照第 20 行（固定 `STALE_SECONDS`）、第 36 行（只看键名是否为 `kind/scope/title`）、第 47–49 行与第 55 行（仅按时间戳超 24h 收集文件路径，截断前 10 条）；对照 `team/role_skills.py` 快照 `PROFILES["yunchi"]` 的「进度与阻塞台账」与「容量与排期平衡」（约第 197–214 行）。
- 事实（A 级）：探针没有读取 `ttl` 字段（团队看板认领指令口径中存在 `ttl=7200` 这类参数，说明条目可能自带 TTL，但是否落盘为同名字段本轮未验证）；没有按 `kind`（claim/plan/finding）或任务状态（done/released）区分仍在生效的认领；`stale_files` 只输出文件路径且最多 10 条。
- 推断（改进点）：当前输出无法回答 PMO 验收所需的「哪个任务 blocked、解封责任人是谁、下一步动作是什么、是否超过 24 小时未升级」，也不包含容量四项（并发槽、显存/内存、模型限流、预算）与 20% 缓冲余量信息，不能单独支撑本轮「容量与排期平衡」验收。

## 5. 容量与排期平衡检查口径（不依赖未验证数字）

在可用并发槽 `C` 实测出来之前，排期规则如下（`0.8` 对应技能卡「预留 20% 缓冲」，来源：`role_skills.py` 快照 `PROFILES["yunchi"]` 第 210 行）：

1. 可排并发上限：`floor(0.8 × C)`；当 `C` 较小导致 `floor(0.8 × C) = 0` 时，最多保留 1 个关键路径槽并显式登记「缓冲不足风险」，不得按满槽 `C` 排满。
2. 每个入波次任务必须同时给出四项资源估值：并发槽占用、峰值显存/内存、模型限流消耗、预计费用；任一项超过实测可用额度即移入下一波次。
3. 优先级排序：关键路径与已阻塞解封任务优先，P2/P3 职能巡检类任务作为可让位波次（本轮 DUTY 优先级 3，属于超载时优先顺延/降频的对象）。
4. 超载降级方案（预先写入排期，不等 OOM 或超预算后补救）：
   - 训练/评测任务：先缩小 `steps`/`batch` 做 CPU 或单卡小步冒烟，保留核心一致性断言，不扩大并发；
   - 巡检/文档类任务：合并波次、错峰到空闲窗口，单次只跑 1 个探针进程；
   - 接近预算硬停线：暂停非主线模型调用，只做本地只读脚本与离线统计。

以上属于**排期规则（推断/规范应用）**，不是当前负载实测结论；当前负载结论仍为「未验证」。

## 6. 下一步动作与最小改进行动

| 序号 | 动作 | 责任人 | 时限 | 验收物/证据 | 当前状态 |
| --- | --- | --- | --- | --- | --- |
| A1 | 在下一轮允许 `[[shell:]]` 的轮次执行 E1 四条命令，确认正式 `board_health.py` 路径与内容，贴真实 stdout/stderr 与退出码 | 云迟 | 2027-01-02 24:00 前 | 真实命令输出落盘到本报告续篇或 `docs/DUTY-20270102-yunchi-board_health-run.md` | 未执行（受本轮纯推理约束） |
| A2 | 用 `Select-String` / 读取调度器 board 写入代码，确认看板条目真实落盘路径、TTL 字段名与状态字段（claim/release/done） | 云迟（需要时 @长庚 提供调度器 board 存储位置） | 2027-01-02 24:00 前 | 文件路径+行号，消除 P1 中「真实看板位置未验证」 | 未验证 |
| A3 | 确认正式探针后做最小补丁：输出 `scanned_dirs`/`missing_dirs`/`read_errors`；有读取错误或正式目录缺失时 `ok=false`、退出码非 0；过期判定结合条目 `ttl`（无 `ttl` 才回退 24h）并过滤已完成/已释放条目 | 云迟（代码评审走墨岩/白露既有闸门） | 2027-01-03 12:00 前 | `team/probes/board_health.py` 补丁 + 对应单测（覆盖目录缺失、坏 JSON、TTL 未过期不误报 3 类用例） | 待 A1/A2 后实施，避免盲改未见过的正式文件 |

本轮最小可立即落盘的改进行动即**本报告**：先把「探针未实测」「正式探针路径待核实」「容量四项未实测」固定成可跟踪条目，并给出带责任人与时限的解封动作；不在未读正式 `team/probes/board_health.py` 的情况下直接整文件覆盖它。

## 7. 自检结果

- 岗位使命与检查标准是否引自真实技能卡：是，来自注入的 `team/role_skills.py` 快照 `PROFILES["yunchi"]`；未编造技能来源编号（`S07/S08/S25` 为快照原文）。
- 是否引用历史 DUTY 巡检报告充当本轮证据：否；L3/L4 中的历史 landed 记录未用作探针结果。
- 是否伪造 `board_health` 或 `role_skills.py show yunchi` 的 stdout：否；明确标为「未拿到/未验证·待执行」，未给出虚构 JSON 数字。
- 问题清单是否有具体文件路径+行号：P1–P3 均指向注入快照的精确行号（第 17–19、20、26–33、36、47–57、60–62 行），并标注快照所在 outbox 路径与正式路径未核验的限制。
- 已实测 / 推断 / 未验证是否分开：是。已实测仅限静态阅读注入快照；P1/P2 的后果影响与 P3 的改进价值标为推断/改进点；探针运行结果与容量数值全部标未验证。
- 证据分级自查：E2 源码引用为 A 级（有快照路径与行号）；本轮探针动态结论无 A 级运行证据，故总巡检结论保持「未验证」，不判 PASS/FAIL（未达 C 级裸断言交差，已写明原因与下一轮可执行命令）。
- 交付格式：仅文字、Markdown 表格与代码块，无图片/mermaid；至少一个 `file:` 围栏落盘到 `docs/`。
