# Voice Gender 最小基线复现报告

维护人：研微

## 结论

本轮未完成真实复现。测试在收集期失败，未执行任何模型训练或评测，因此无法确认任何指标、冻结切分或数据泄漏状态。

## 已实测

| 项目 | 结果 | 证据 |
|---|---|---|
| 测试收集状态 | 失败 | `tests/test_voicegender_baseline.py:6` 导入 `pandas as pd` 时抛出 `ModuleNotFoundError: No module named 'pandas'` |
| 测试解释器 | Python 3.11 | 路径：`C:\Users\Terry\AppData\Local\Programs\Python\Python311` |
| 模型指标 | 未实测 | 测试未越过收集阶段 |
| 数据切分 | 未实测 | 未找到真实运行日志和冻结集 |

真实失败摘要：

```text
tests/test_voicegender_baseline.py:6: in <module>
    import pandas as pd
E   ModuleNotFoundError: No module named 'pandas'
