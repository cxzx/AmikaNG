# T347 VoiceGender 冻结测试集封存与泄露审计诊断方案

## 结论

本轮只交付诊断方案，不修改源码、数据或冻结文件。

失败根因不是冻结集本身已确认存在或不存在泄露，而是审计报告对“精确重复”与“跨切分重复”的计数单位不一致：回归测试要求跨训练切分只按规范化后的唯一重复键计数一次；当前实现返回了 2 条，而测试期望 1 条。

因此，现有证据只能说明自动审计实现未通过回归测试，不能据此声称冻结集已封存、比例准确为 15%、原始数据无重复或无泄露。

- 冻结测试集比例：任务口径要求 15%，实际比例待核实。
- 原始数据 SHA-256：玄圃尚未提供，待核实。
- 原始数据行数：玄圃尚未提供，待核实。
- 冻结集内部精确重复：测试期望唯一重复组 1 个，实际通过。
- 跨训练切分重复：测试期望唯一重复键 1 个，实际返回 2 个，未通过。
- 近重复和长 n-gram：没有真实数据运行结果，未验证。
- 版本封存：未验证，报告中的 `sealed` 不得设为 `true`。

## 证据

| 类型 | 来源 | 可核验事实 | 限制 |
|---|---|---|---|
| 任务口径 | prompt-94528-1798881127351.txt，第 5-9 行 | 要求对 15% 冻结测试集做去重、近重复、长 n-gram 审计，并写版本哈希与审计报告 | 是任务要求，不是实测比例 |
| 原始数据依赖 | 同上；第 10-11 行附近 | 原始数据 SHA-256 和行数依赖玄圃提供，当前待核实 | 无数据指纹，不封存 |
| 失败日志 | 上次未通过真实原因摘录 | 冻结集内部精确重复检查通过；跨训练切分检查得到 2，期望 1 | 实测日志是当前唯一跨切分计数证据 |
| 回归测试 | `tests/test_voicegender_freeze_audit.py:44` | `exact_duplicates_cross_split["train"]` 的长度应为 1 | 源码原文未在本轮提供完整快照 |
| 审计入口 | 历史证据摘录中的 `scripts/voicegender_freeze_audit.py` | 仓库应包含冻结集审计实现 | 当前未取得真实源码快照，不能声明某具体函数行号 |
| 回归入口 | 历史证据摘录中的 `tests/test_voicegender_freeze_audit.py` | 仓库应包含回归测试 | 当前未取得真实源码快照，不能声明未摘录断言 |

失败日志原文摘要：

```text
findings = report["findings"]
self.assertEqual(len(findings["exact_duplicates_internal"]), 1)
self.assertEqual(
    len(findings["exact_duplicates_cross_split"]["train"]), 1
)
AssertionError: 2 != 1
FAILED [凭据].py::VoiceGenderFreezeAuditTests::[凭据]
1 failed, 5 passed in 0.75s
