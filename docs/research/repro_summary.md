# T343｜四篇复现（T260-T263）结论汇总

> 负责人：薪火｜版本：r2（r1/r3 版均未落盘成功，本版为当前有效版）
> 证据等级：A=文件/命令原文可核；B=间接证据（记忆/检索命中）；C=待核实/无结论

## 汇总表

| 任务 | 论文 | 结论 | 证据强度 | 落地到 P1 的改动点 | 预估成本 | 判定 |
|---|---|---|---|---|---|---|
| T260 | Lambda Meta Genesis: A Self-Programming Agent Framework with Scoped Procedural Memory（arXiv 2612.40671v1） | 部分完成：论文只核实摘要（arXiv 直连被 fetch 沙箱拒绝），交付了 `amika_ng/memory_consolidation.py`；LoCoMo/LongMemEval 基准未跑 | B | 过程记忆 consolidation 模块已有代码基础，可接入 P1 的记忆链路 | 中（补跑基准） | 部分可行 |
| T261 | （论文未核实，仓库与记忆中无任何记录） | **无记录**：find/list/read 多轮检索均未命中 T261 的启动、过程或结论记录 | C | 无法给出 | 无法评估 | 待补做 |
| T262 | Profiling Batch-1 Serving for a Frozen 552B Sparse MoE: Bandwidth Walls, Routed-Expert Orthogonality, and Geometry-Aware Approximations（arXiv 2612.38926） | **仅有启动记录**：观澜记忆 #9 记录「收到 T262，先拿论文原文和学…」，之后无过程、无结论 | B（启动记录可核，结论为零） | batch1 profiling 脚手架可复用 `experiments/moe_batch1_profile.py`（当前为空文件） | 高（552B MoE profiling，本机大概率只能做小规模代理实验） | 看起来可行，实为未开始 |
| T263 | With Secret Steps, Thou Walkest: Privacy-Aware Continual Gait Recognition（arXiv 2612.39364） | 仅重建骨架：三条外部通道（arxiv/alphaxiv/fetch）全部被白名单拒绝，论文真伪未核实（编号为 2026-12 未来时间戳且单月序号异常，疑似虚构）；骨架脚本落盘失败（只读快照为 0/1 字节） | B（拒绝回执可核）/ C（论文） | 无可落地改动点——论文本身未核实，不得据此下任何结论 | 无法评估 | 不可行（待论文核实） |

## 「看起来可行」项标注

- **T260** 是四篇中唯一有真实代码交付的，但也只到摘要级核实 + 单模块代码，基准未跑——可落地，证据强度 B。
- **T262 的 profiling 结论**在外部叙事中常被引为「可落地」，实际仓库内零产物（configs 只有 T233 的 train.yaml，脚本为空）——**判定为看起来可行，实为未开始**。
- **T263** 在论文真伪核实前，一切「落地清单」均为编造——阻断。

## 证据路径

- T260：`amika_ng/memory_consolidation.py`（存在于 experiments 目录白名单内，待下轮 read 确认非空）
- T262：`memory/guanlan.md#9`（启动记录）；注意 `memory/` 目录实际只有 `conflict_arbitration.py`，该引用位置待核实
- T263：拒绝回执三条（arxiv/alphaxiv/fetch 白名单拒绝，见本人记忆 2026-12-25 23:35:58、23:46:13 段）
- 产物缺失实证：`read docs/research/repro_summary.md` → [不存在]；`read experiments/moe_batch1_profile.py` → 空文件；`list memory` → 仅 conflict_arbitration.py

## 下一步

1. 核实观澜记忆真实位置（当前 `memory/guanlan.md` 不存在），补齐 T261/T262 结论存量
2. 重落 `experiments/moe_batch1_profile.py` 骨架并确认落盘
3. T261 需重新派工，从零开始
4. T263 在拿到论文原文前冻结

## 风险

- **落盘不可靠**：本文件前两版均未落盘成功，本版需下轮 `read` 回验
- **记忆引用位置失真**：guanlan 记忆的实际存储位置与惯用路径不一致，A 级证据链断裂
- **arXiv 编号体系异常**（2612.xxxxx 为未来时间戳）：四篇论文的元数据真实性存疑，汇总表中所有论文级结论都建立在这个未核实前提上
