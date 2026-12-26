# 单变量复现方案：Mem0 式记忆固化的本地开销与机制有效性

> 填写纪律：先填完整张方案再运行实验；运行后不得修改阈值、样本量或判定规则。确需修改时，另存为新版本并说明原因，原结果保留为失败或无效记录。

- 方案 ID：REPRO-20261227-01
- 结论来源：arXiv:2504.19413（Mem0）；本地凭据 docs/academic/2026-12-26-mem0-consolidation.md；实现 amika_ng/memory_consolidation.py
- 基线 commit：待核实（执行时以 `git rev-parse HEAD` 实际输出为准，填入实测记录）
- 实验环境：Windows 11 / D:\AmikaNG 仓库；Python 版本待核实（执行时记录 `python --version`）；CPU 运行，无 GPU 依赖
- 随机种子：seed = 20261227（仅用于评测样本抽样；LLM 调用非确定性，无法固定，如实记录）
- 方案冻结时间：2026-12-27T01:10:00+08:00

## 1. 假设

- 原结论：Mem0 论文报告相比全上下文基线，p95 延迟 -91%、Token 消耗 -90%（+26% 效果提升为另一独立数字）。本地凭据已将三项 ROI 数字全部降为 C 级"不采信，需本地复测"。
- 可检验假设 H1：在 AmikaNG 本地对话场景中，启用记忆固化（处理组）相对「全部历史记忆注入」基线（对照组），每轮注入上下文的 token 量 p95 下降 ≥ 50%。
- 零假设 H0：token p95 相对下降不足 50%（论文的 -90% 在本机明显不可迁移，预设更保守的本地阈值）。
- 结论适用边界：仅限本仓库 mock 对话数据 + 本机配置的 LLM 客户端；不对 LoCoMo 等论文基准数字外推。效果指标（+26%）本方案不测（无本地评测集），只测成本侧。

## 2. 自变量（只允许 1 个）

- 自变量名称：context_injection_mode
- 变量含义与作用位置：每轮对话注入 LLM 的记忆上下文来源——A=全量记忆检索结果全部注入；B=经 Consolidator 固化后的 facts（k 条）注入
- 基线水平 A：raw（memory.search 全量 k=10 原文注入）
- 处理水平 B：consolidated（同一 k=10，但内容为固化后记忆）
- 其他允许取值：无
- 代码/配置入口：amika_ng/memory_consolidation.py 的 `Consolidator.consolidate_sync()` 与 `_write()`；测量脚本 experiments/run_repro.py --paper mem0
- 唯一性检查：两组共用同一对话数据、同一 memory_store 初始快照、同一 LLM 客户端配置；执行前 diff 配置仅含 injection_mode 字段

## 3. 控制变量清单

| 控制变量 | 固定值或取值规则 | 配置字段/函数/环境项 | 核验方式 |
|---|---|---|---|
| 数据版本与切分 | 固定对话集，执行前计算 sha256 | data/conversations/*.jsonl | sha256sum |
| 模型与初始化 | 同一 LLM 客户端与配置 | amika_ng agent 配置 | 配置 diff |
| 训练/推理超参数 | 固定 k=10、max_turns=20、单轮 ops 上限 8 | Consolidator 构造参数 | 配置 diff |
| 提示词与解码参数 | 固化 prompt 固定为 _PROMPT 原文 | memory_consolidation.py | git diff 为空 |
| 运行硬件与并发 | 本机 CPU，并发 1 | 环境快照 | `python --version` + `systeminfo` 摘要 |
| 软件版本 | 同一依赖环境 | requirements 锁 | `pip freeze` 快照 |
| 评测脚本与口径 | 同一脚本同一 commit | experiments/run_repro.py | git diff 为空 |

## 4. 样本量与来源

- 样本来源：本地合成对话集 data/conversations/（待核实：目录是否存在；不存在则由 run_repro.py 按 seed 生成 30 段固定模板对话并保存哈希）
- 样本定义：一段完整多轮对话 = 1 个样本
- 基线组样本量 n_A：30（探索性，非功效计算）
- 处理组样本量 n_B：30（配对，配对数 n=30）
- 样本量依据：探索性小样本，明确标注为探索性；只做点估计 + 配对 bootstrap 95% CI
- 抽样方法：seed=20261227 顺序抽取
- 排除规则：仅限 LLM 调用抛异常或超时 >60s 的对话记为无效；禁止按 token 好坏剔除
- 独立重复次数 r：r=1（探索性）；token 计数为确定性，r=1 可接受
- 数据泄漏检查：合成对话与记忆库初始内容分离，无训练环节

## 5. 指标与阈值

| 指标角色 | 指标名称与公式/口径 | 方向 | 基线参考值 | 阈值 | 聚合与统计口径 |
|---|---|---|---|---|---|
| 主指标（唯一） | tokens_p95 = 每轮注入上下文 token 数（whitespace 分词近似）的 p95，单位 tokens | 越小越好 | A 组实测值（运行时得出） | B 相对 A 下降 ≥50% | 配对 bootstrap 95% CI（1000 次重采样） |
| 护栏指标 | 固化阶段 LLM 调用失败率 | 越小越好 | 0 | ≤10% | 失败次数/总运行 |
| 护栏指标 | 固化耗时 p95 | 越小越好 | N/A（首次记录） | 仅记录，不判越界 | p95，单位秒 |

- 测量脚本与命令：`python experiments/run_repro.py --paper mem0 --seed 20261227 --steps 30`
- 原始结果保存位置：experiments/results/REPRO-20261227-01/（含 stdout/stderr 与 results.json）
- 多 seed 口径：单 seed，N/A
- 多重比较：主指标唯一；耗时、失败率为护栏，效果类指标不测

## 6. 判定规则（通过 or 打回）

- 执行前检查：配置 diff 仅含 injection_mode；数据哈希、脚本 commit、种子一致；结果文件齐全非空。
- 通过：①执行前检查全过；②tokens_p95 相对下降 ≥50%；③配对 bootstrap 95% CI 下限 > 50%；④护栏失败率 ≤10%。
- 打回：任一条不满足即"打回"，不得改写为"部分通过"。
- 作废：配置 diff 不唯一、脚本被改、数据哈希不符、环境崩溃——重跑并保留日志。
- 结论表述上限：通过后只写"在本合成对话集 + 本机 LLM 配置内，token 成本侧复现支持 Mem0 论文的压缩方向；论文的 -90%/-91% 绝对值不迁移、效果侧 +26% 未验证"。

## 7. 失败归因分类

沿用 repro_template F1–F7。本方案特别注意：
- F1：若 Consolidator 未被 run_repro.py 正确接线（LLM mock 未注入），判 F1，加生效性断言后重跑。
- F7：若排除 F1–F6 后 token 下降仍 <50%，记否定结论——本地场景下固化压缩收益不足，缩小凭据中"异步固化"建议的适用范围。

## 实测记录（执行后填写，不覆盖上方预注册内容）

- 实际开始/结束时间：待填
- 实际命令：待填
- 退出码：待填
- 原始 stdout/stderr 路径：待填
- 机器可读结果路径：待填
- 实际配置 diff：待填
- 结果汇总：待填
- 最终判定：待填
- 失败分类代码与证据：待填
- 与原结论的关系：待填；适用范围限制：待填

---

## 待核实清单（不臆测）
1. data/conversations/ 是否存在现成对话集——`[[list:data]]` 核对
2. experiments/run_repro.py 是否已支持 `--paper mem0`——`[[read:experiments/run_repro.py]]` 核对
3. memory_store 的 `add(kind=, source=)` 真实签名（凭据中 @砚舟 项）——`[[read:amika_ng/selfmodel/memory_store.py]]` 核对
