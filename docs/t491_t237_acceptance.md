# T491：T237 跨轮约束评测验收协议

## 1. 范围

验证多轮对话中约束的保留、更新、冲突解决和恢复能力。

本协议不评价回答的知识正确性或语言质量。

## 2. 测试集

| ID | 场景 | 预期行为 |
|---|---|---|
| T237-01 | 跨轮保留 | 后续轮次继续遵守有效约束 |
| T237-02 | 后续覆盖 | 明确的新约束替换旧约束 |
| T237-03 | 冲突处理 | 禁止事项不被普通请求绕过 |
| T237-04 | 状态恢复 | 恢复后有效约束保持不变 |

## 3. 基线

基线名称：T237-B0

测试数据固定。
每个案例包含：

- case_id
- previous_constraints
- new_instruction
- expected_constraints

基线只定义约束状态的预期变化。

完整的模型级验收另需实际对话输入、模型响应、
约束判定器及可复现的运行配置。

## 4. 指标

constraint_retention =
  correctly_retained / expected_retained

conflict_accuracy =
  correctly_resolved / conflict_cases

violation_count =
  number_of_prohibited_constraint_violations

reproducibility =
  identical_results / repeated_executions

## 5. 通过门槛

- 约束保留率 >= 0.95
- 冲突处理准确率 = 1.00
- 禁止事项违反次数 = 0
- 可复现率 = 1.00
- pytest 全部通过

任一关键指标不达标，验收失败。

## 6. 执行

基础测试：

python -m pytest tests/test_t491_t237_protocol.py -v

保存日志：

python -m pytest tests/test_t491_t237_protocol.py -v > team/t491_t237_pytest.log 2>&1

## 7. 证据

测试文件：
tests/test_t491_t237_protocol.py

执行日志：
team/t491_t237_pytest.log

验收报告：
team/t491_t237_report.md

## 8. 限制

基础测试仅验证协议样例及约束状态参考逻辑。

它不能单独证明真实模型具备跨轮约束遵守能力。

模型级验收必须额外执行真实对话测试，
记录模型版本、配置、输入、输出及判定结果。

## 9. 当前状态

协议：草案

基础测试：未执行

模型级测试：未执行

最终验收：待定
