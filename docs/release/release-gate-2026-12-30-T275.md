# 发版闸门终审记录 · T275
- 日期：2026-12-30
- 终审人：墨岩（CTO）
- 对象：本周进入 review 的补丁
- 结论：**不通过（有条件放行前先补齐以下三项）**

## 终审明细
| # | 对象 | 可回滚 | 有测试 | 越界 | 结论 | 缺口 |
|---|---|---|---|---|---|---|
| 1 | amika_ng/research/draft.py（0.12.0） | 是 | 未验证 | 否 | 不通过 | ① Results 段死代码 `refs`（计算未使用）；② Discussion 段 `sup = [c_ for c_ in project.claim`（快照截断，疑缺 s，未验证）；③ `abstract_bilingual` 返回值 `ab` 在 draft_paper 中未被消费（未验证全文）；④ 无配套测试 |
| 2 | amika_ng/research/__init__.py | 是 | 不适用 | 否 | 不通过 | L41/L42 from-import 重复；L65/L66 __all__ 条目重复 |
| 3 | tests/test_release_selfcheck.py:32,50 | — | — | — | 未验证 | 记忆线索：疑似函数名非法；发版前必须实跑 pytest 核实 |

## 证据
- draft.py 快照（前 11000 字，调度器只读贴出）：Results 段 `refs = "".join(f" {c(sid)}" ...)` 后续未引用；Discussion 段截断于 `project.claim`。
- 跨文件调用点清单：`__init__.py` L41–L42、L65–L66 重复导入/导出。
- runtime/pydeps/sympy/release.py：__version__ = "1.14.0"（不在 review 范围，runtime/ 禁改）。

## 放行条件（全部满足才给 release draft）
1. 确认/修复 draft.py Discussion 段与 `ab` 未消费问题；
2. 删除 `refs` 死代码；
3. 去重 __init__.py 导入与 __all__；
4. `pytest tests/ -q` 退出码 0，日志路径写回本文件。

## 风险
- draft_paper 若含拼写级缺陷，0.12.0 学术导出全路径阻塞。
- 无测试防线，回滚只能依赖 git revert。
