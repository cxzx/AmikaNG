# 职能｜白露岗位探针巡检（board_health）

> 成员 bailu 交付；模型通道未使用 file 围栏，由调度器自动落盘全文，保留原始结论与证据。

我先执行岗位技能卡与探针，再按真实输出核对仓库状态。

正在落盘巡检文档；将明确区分已执行证据、推断与未验证项。

【白露｜测试与质量负责人】

结论：巡检未执行完成。岗位技能卡和 `board_health` 命令均因当前工具返回 `Permission denied because no interactive user response was available` 而未取得真实输出；不能伪造探针数据或结论。

```file:docs/bailu-board-health-2027-01-02.md
+# 白露岗位巡检｜board_health
+
+## 岗位使命
+
+白露负责用分层测试、双轨评测和证据链守住质量，不让坏改动过关。本轮重点为缺陷复现与证据链：
+
+- 缺陷报告包含环境、步骤、期望、实际、日志、最小复现和可疑根因。
+- 第三人能按报告复现。
+- 修复后有回归测试且不复发。
+
+证据来源：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的 `bailu` 岗位技能段。
+
+## 检查范围
+
+- 岗位技能：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
+- 本轮探针：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`
+- 任务边界：`DUTY-20270102-bailu-r2`
+- 检查目标：团队看板认领、计划和发现条目健康状态
+
+## 证据
+
+### 岗位技能
+
+白露技能卡要求缺陷复现先最小化输入，再收集日志和版本，定位数据、代码、配置或环境层问题，并给出回归用例。
+
+验收标准：第三人可复现，修复后回归测试通过且不复发。
+
+### 探针实现
+
+任务快照中的 `board_health.py` 实现表明：
+
+- 候选目录为 `team/board`、`team/data`、`team`
+- 收集包含 `kind`、`scope` 或 `title` 的顶层 JSON 对象或顶层数组元素
+- 超过 `24 * 3600` 秒且时间字段为数值 epoch 的条目计为过期
+- 固定返回 `probe`、`ok`、`entries`、`stale`、`stale_files`、`checked_at`
+- 无数据文件时返回空条目状态，不报错退出
+
+### 实测状态
+
+已尝试执行：
+
+```text
+cd C:\Users\Terry\DoubaoWork\AmikaTest\team
+python role_skills.py show bailu
+python team/probes/board_health.py
+```
+
+实际工具结果：
+
+```text
+Permission denied because no interactive user response was available.
+Retry in an interactive session so the user can approve it, or try an interactive session.
+```
+
+因此没有真实探针 JSON 输出；`checked_at`、`entries`、`stale` 和 `stale_files` 均未验证。
+
+## 问题清单
+
+| 优先级 | 问题 | 证据 | 状态 |
+|---|---|---|---|
+| P1 | 无看板数据与看板健康均返回 `ok=true` | `board_health.py` 的 `_summary()` 固定返回 `"ok": True`；候选目录无文件时 `entries=0` | 已核对实现；运行态未验证 |
+| P1 | 时间字段仅支持数值 epoch，ISO 8601 字符串不会触发过期判断 | `_summary()` 要求 `ts/time/created` 为 `int` 或 `float` | 已核对实现；影响为推断 |
+| P2 | 顶层列表或对象之外的嵌套结构不会递归收集 | `_load_entries()` 不递归展开嵌套字典 | 已核对实现；影响为推断 |
+
+## 下一步动作
+
+1. 在已获交互权限的环境中执行：
+
+```text
+cd C:\Users\Terry\DoubaoWork\AmikaTest\team
+python role_skills.py show bailu
+python team/probes/board_health.py
+```
+
+贴出两条命令的原始输出；探针输出应保留完整 JSON，不做事后改写。
+
+2. 最小修复探针状态语义：
+
+- 区分“未配置候选目录”“候选目录为空”和“成功读取条目”。
+- 支持数值 epoch 与 ISO 8601 时间。
+- 为每类输出设回归测试。
+
+建议最小回归用例：
+
+- 无数据文件：明确返回未配置或无数据状态，不允许返回健康成功。
+- 数值过期时间：`stale=1`。
+- ISO 过期时间：`stale=1`。
+- ISO 未过期时间：`stale=0`。
+- 非列表且无看板字段的非法 JSON：不计入条目。
+
+## 风险
+
+- 当前未取得真实探针输出。
+- 无法确认当前环境中是否存在看板数据。
+- `entries=0` 或 `stale=0` 不足以证明看板健康。
+- 上述两个 P1 风险可能在巡检中掩盖缺失数据或漏报过期认领。
+
+## 自检结果
+
+- 岗位使命：已核对
+- 检查范围：已明确
+- 证据：已区分实现证据、推断和未验证项
+- 问题清单：3 项
+- 实测状态：已如实标记为未执行
+- 下一步：已给可复现命令和最小回归用例
+- 未做无依据的历史结论复用
+- 未声称探针已真实运行
+
+结论风险：未验证，不通过。修复后需以真实探针输出和回归测试重新评审。
+```
