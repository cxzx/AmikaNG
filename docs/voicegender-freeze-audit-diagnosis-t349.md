# T349 VoiceGender 冻结测试集封存与泄露审计诊断方案

## 结论

根因不是审计参数缺失，而是封存判定把“没有测试集持有原始数据的证据”误判成了可封存。最小修复是让 `sealed=true` 同时满足真实冻结集、真实训练集、原始数据行数和 SHA-256 都已提供且通过审计；任一输入缺失或审计发现泄露，都返回 `sealed=false`。本轮只交诊断方案，不改源码。

真实冻结集、真实训练集、玄圃提供的原始数据 SHA-256 与行数均未取得。按现有失败证据，`audit_freeze_test_set(test)` 在只有临时测试文件时返回了 `sealed=true`，与验收断言相冲突；因此复测结论保持未封存。

## 证据

| 项目 | 证据 | 当前结论 |
|---|---|---|
| 失败测试 | `tests/test_voicegender_freeze_audit.py:54`：调用 `audit_freeze_test_set(test)` 后断言 `self.assertFalse(audit["sealed"])`；失败日志为 `AssertionError: True is not false` | 现有实现把输入缺失也当作封存成功 |
| 自动裁决摘要 | 任务提示中的回归摘要：`FAILED [凭据].py::VoiceGenderFreezeAuditTest::[凭据]`，共 `1 failed, 4 passed` | 最小修复必须先修复封存前置条件 |
| 待获取数据 | 原始数据 SHA-256、原始行数、真实冻结集、真实训练集均未取得 | 无法证明封存或执行真实泄露审计 |
| 审计范围 | 当前任务要求对冻结测试集执行精确去重、近重复审计和长 n-gram 审计，并写版本哈希与审计报告 | 实测未验证 |

失败日志中的路径、行号和断言均来自本轮任务只读快照。实现源码未在本轮读取到可核验的完整片段，因此本方案不声称具体缺陷代码行。

## 根因

1. 封存状态可能只由审计例程是否执行成功决定，而未把输入完整性纳入强制前置条件。
2. 临时测试文件不足以代表真实冻结集；它不应触发 `sealed=true`。
3. 缺少玄圃提供的原始数据 SHA-256 和行数时，无法核验数据版本，也无法证明去重与泄露审计覆盖完整数据。
4. 在没有真实训练集和冻结集的情况下，不能区分“无泄漏”和“未执行审计”；前者不能等于后者。

推断：修复前的直接风险是将未审核数据集展示为已封存。事实证据限定为失败测试和任务给出的缺失输入清单；上述实现缺陷中的“只由...”在完整源码核验前标为待核实。

## 最小修复方案

不改源码，但修复落地时应按以下规则实施：

1. 在审计入口增加数据完整性校验：
   - 冻结测试集非空且每条文本可规范化。
   - 真实训练集已提供且可读取。
   - 原始冻结集 SHA-256 已记录。
   - 原始冻结集行数已记录且与实际读取行数一致。
   - 去重、近重复和长 n-gram 阈值已记录在审计版本中。
2. 只有在上述前置条件全部满足且审计完成后，才允许候选封存。
3. 精确去重使用规范化后的唯一键；跨输入切分时的重复计数不得把同一规范化文本重复累加。
4. 报告中至少记录：
   - 冻结集版本；
   - 冻结集 SHA-256；
   - 冻结集行数；
   - 原始数据 SHA-256 与行数；
   - 训练集 SHA-256 与行数；
   - 精确重复数；
   - 近重复数；
   - 长 n-gram 命中数；
   - 阈值；
   - `sealed`；
   - 审计时间和审计器版本。
5. 单元测试中保留临时唯一样本反例，并要求它返回 `sealed=false`；只有填齐真实输入和基准哈希后才允许 `sealed=true`。

建议最小实现片段：

```text
def audit_freeze_test_set(test_path, train_path=None, expected_sha256=None,
                          expected_rows=None, near_threshold=None,
                          long_ngram_threshold=None):
    if (train_path is None or expected_sha256 is None or expected_rows is None
            or near_threshold is None or long_ngram_threshold is None):
        return {
            "sealed": False,
            "reason": "missing_required_audit_inputs",
        }

    # 读取 freeze/test、训练集，校验 SHA-256 与行数；
    # 执行规范化去重、近重复与长 n-gram 审计。
    # 只有所有校验通过且零泄漏时返回 sealed=true。
