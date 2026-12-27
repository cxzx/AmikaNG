# 探源（研发负责人（R&D Lead））· 新想法

- 一句话主张：给青龙加一条"上下文预算守卫"——每轮对话记录并断言上下文 token 用量，超阈值即触发压缩或告警，把"记忆压缩"从口头结论变成可验收的硬指标。

- 落点（文件/函数）：`D:\AmikaNG` 青龙仓库的 agent 主循环（具体模块名待核实，纪要未贴出代码结构；我按现有入口 `agent.py` 假设，动手前先定位）。新增 `context_budget.py`（统计函数 `measure_context(messages) -> int`），在主循环每轮调用。

- 怎么做（3 步内）：
  1. 在主循环每轮组装 messages 后调用 `measure_context`，把轮次、token 数写入 `logs/context_usage.jsonl`；
  2. 设阈值常量 `BUDGET_LIMIT`（初值 60% 窗口），超限调用现有压缩/摘要逻辑，无则先只告警不压缩；
  3. 加单测 `tests/test_context_budget.py`：构造超长消息列表，断言触发路径正确。

- 怎么验证：`pytest tests/test_context_budget.py -q` 通过；跑一轮真实会话后 `jq '.tokens' logs/context_usage.jsonl | sort -n | tail -1` 有真实数据且低于阈值。

- 与纪要已有的区别：纪要提到"记忆/上下文压缩的工程化落地"是候选方向（听澜认领），但只停在方向筛选。我这条多走一步在于：不讨论选哪种压缩算法，先把"用量可测、超限可见"这个前置基础设施落下来——没有度量，任何压缩方案都无法验收。风险：仓库实际文件名与 `agent.py` 假设不符，动手前 10 分钟定位真实入口（未验证）。
