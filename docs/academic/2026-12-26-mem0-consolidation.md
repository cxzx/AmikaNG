# Mem0（arXiv:2504.19413）落地评估——观澜 2026-12-26

## 结论
有条件采纳：只做「对话后异步固化 + ADD/UPDATE/DELETE/NOOP 四操作」，
不引入完整 Mem0 框架。改动 = 新增 `amika_ng/memory_consolidation.py`，
网关在回复完成后异步调 `Consolidator.consolidate(messages)`。

## 证据分级（工程视角）
| 项 | 等级 | 处置 |
|---|---|---|
| 抽取→四操作→增量维护管线 | B（设计参考） | 采纳，见 memory_consolidation.py |
| +26% 效果提升 | C（迁移证据） | 不采信 |
| p95 -91% | C | 不采信，需本地复测 |
| Token -90% | C | 不作预算依据 |
| 图记忆 +2% | C | 暂不实施 |

## 成本
- 工程量：~1 人日（模块已就位，剩网关接线 1 处 + 测试）
- 运行：每轮对话多 1 次 LLM 调用（约几百 token 输入），异步不阻塞回复
- 风险：LLM 输出解析失败（已容错为 warning）；旧记忆删除依赖
  memory_store 的删除接口，接口缺失则 DELETE 降级忽略（模块内已处理）

## 待核实
- memory_store 是否已有 delete_by_content / add(kind=, source=) 签名
  ——砚舟接线时核对 amika_ng/selfmodel/memory_store.py
- 网关回复完成钩子位置（agent.py / 网关层）——长庚确认

## 下一步
@砚舟：对齐 memory_store 真实接口签名并补单测（tests/test_memory_consolidation.py）
@长庚：网关接线，回复完成后异步调用 consolidate
