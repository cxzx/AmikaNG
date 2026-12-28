# T125 · 龙女五态表达状态机：说明与验收

## 落点说明

真实源码位置：`amika_ng/expression/state_machine.py`；测试：`tests/test_expression_state_machine.py`。
任务文本写的 `os/AutoDriveOS/src/` 与仓库实际导入路径（`from amika_ng.expression.state_machine import ...`）不符，本轮按真实仓库落点交付，不制造第二份真源。如需迁移到 `os/AutoDriveOS/src/`，走 ADR 由墨岩裁决。

## 五态定义

| 状态 | 值 | 语义 |
|---|---|---|
| 平静 | calm | 默认态；无事件/未知事件/缺失输入都回落到它 |
| 好奇 | curious | question / explore / curiosity |
| 开心 | happy | success / positive_feedback / celebration |
| 困惑 | confused | error / confusion / unknown_intent |
| 关心 | caring | help / comfort / concern |

## 转移规则（确定性，无内部记忆）

- 输入三种形态：`"事件名"` 字符串、`{"type": 事件名}`、`{"emotion": 状态名}`。
- 事件名先 `strip().lower()` 归一化，再查 `EVENT_TRANSITIONS`；查不到 → calm。
- 显式 `emotion` 优先于 `type`；`emotion` 非法时回落到 `type`，再回落 calm。
- 缺少情绪输入（None / 空字典 / 非法类型）→ 保持平静（满足降级要求）。

## 验收事件序列（固定样例）
