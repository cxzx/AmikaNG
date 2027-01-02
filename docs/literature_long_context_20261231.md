# 青龙模型超长文能力：文献完善与落地方案（2026-12-31）

> 口径：只学习公开论文的方法思想与指标，不复制第三方源码、权重或模型名称设定；本文件不宣称 80M 权重已原生支持长上下文——本轮交付的是可审计的超长文处理管线、RoPE 位置缩放配置、长文自测与门禁，不把外挂检索/压缩冒充权重本体能力。

## 一、本轮检索到的最新/权威文献

### A. 上下文窗口扩展（位置编码/注意力/训练）

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| A Survey on Transformer Context Extension: Approaches and Evaluation | arXiv:2503.13299v2 | 上下文扩展分位置编码、注意力、训练数据、推理压缩多路线，需配套评测 | 先管线+门禁，再训练扩展 |
| YARN: Efficient Context Window Extension of Large Language Models | ICLR 2024 | NTK-By-Parts + 温度/位置插值可低成本扩窗 | `rope_scaling_plan()` 先采用位置插值，YARN 记为下一阶段 |
| LongRoPE: Extending LLM Context Window Beyond 2 Million Tokens | ICML 2024 | 非均匀位置插值+渐进扩展 | 路线图：长文继续训练时采用渐进式扩窗 |
| CoPE: Clipped RoPE as A Scalable Free Lunch for Long Context LLMs | arXiv:2602.05258 | 截断 RoPE 频率改善长文外推 | 路线图：与位置插值做消融对比 |
| Native Position Reindexing for Sparse Attention | arXiv:2611.37952 | 稀疏注意力下重排位置索引 | 路线图：80M 稀疏注意力实验 |
| E²-LLM: Efficient and Extreme Length Extension | ACL 2024 Findings | 无需微调的多位置缩放扩展 | 作为 RoPE 缩放备选方案登记 |
| SWAN-GPT: Efficient and Scalable Approach for Long-Context Language Modeling | arXiv:2504.08719 | 免位置编码/滑动窗口式长文建模 | 后续架构探索，不在本轮改主结构 |
| Thus Spake Long-Context Large Language Model | arXiv:2502.17129 | 长文能力需覆盖数据、结构、训练、评测全栈 | 本轮全栈清单与边界说明 |
| Breaking the Stage Barrier: Single-Stage Long Context Extension | COLING 2025 | 单阶段长文扩展流程 | 路线图：减少多阶段训练成本 |

### B. 长文压缩与 RAG 融合

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| Contextual Compression in RAG for LLMs: A Survey | arXiv:2409.13385 | 压缩可发生在检索前/后、词元/句子/片段层 | 查询聚焦抽取式压缩 + 片段预算 |
| PISCO: Pretty Simple Compression for Retrieval-Augmented Generation | ACL 2025 Findings | 轻量压缩器可显著减上下文成本 | 作为后续训练压缩器参考 |
| xRAG: Extreme Context Compression with One Token | NeurIPS 2024 | 将检索上下文压成少量 token | 路线图：与 80M 适配器结合 |
| Characterizing Prompt Compression Methods for Long Context Inference | ICML 2024 | 提示压缩需按任务比较成本-质量 | 路线图：压缩率-召回率曲线门禁 |
| Retrieval Augmented Generation or Long-Context LLMs? Hybrid Approach | EMNLP 2024 Industry | RAG 与长上下文不是二选一，可混合 | 当前采用混合：长文切块检索 + 预算上下文 |
| Does RAG Really Perform Bad In Long-Context Processing? | arXiv:2502.11444 | RAG 在长文处理上并非天然弱于长窗 | 先做可审计检索管线，不盲目堆窗口 |

### C. 长文能力评测与“Lost in the Middle”

| 文献/基准 | 出处 | 关注能力 | 青龙落地 |
| --- | --- | --- | --- |
| RULER: What's the Real Context Size of Your Long-Context LMs? | arXiv:2404.06654 | 多任务、多长度真实有效上下文评测 | 后续公开基准接入清单 |
| NoLiMa: Long-Context Evaluation Beyond Literal Matching | arXiv:2502.05167 | 非字面匹配长文推理，避免捷径 | 自测中明确标注非字面推理未覆盖 |
| BABILong: Long Context Reasoning-in-a-Haystack | NeurIPS 2024 D&B | 长文多跳推理 | 路线图：多跳长文任务 |
| Sequential-NIAH: Extracting Sequential Needles | EMNLP 2025 | 顺序多针检索 | 路线图：多针顺序任务 |
| U-NIAH: Unified RAG and LLM Evaluation for Long Context NIAH | arXiv:2503.00353 | 区分 RAG 与长窗模型评测 | 自测脚本分开标注管线 vs 权重 |
| Needle Threading: Follow Threads Through Near-Million Haystacks | ICLR 2025 | 近百万级长文线索追踪 | 路线图：超长文本跟踪 |
| Make Your LLM Fully Utilize the Context | NeurIPS 2024 | 中段信息利用需专门训练 | 管线层用首尾重排缓解 lost-in-the-middle |
| Bootstrap Your Own Context Length | arXiv:2412.18860 | 用模型自身合成短到长训练数据 | 路线图：合成长文课程 |

### D. 长文训练与高效结构

| 文献 | 出处 | 可复用思想 | 青龙落地 |
| --- | --- | --- | --- |
| LIFT: Improving Long Context Understanding through Long Input Fine-Tuning | arXiv:2502.14644 | 长输入微调提升长文理解 | 路线图：80M 长文继续训练阶段 |
| Effective Long-Context Scaling of Foundation Models | NAACL 2024 | 长文继续预训练配方与数据比例 | 路线图：长文语料配比与课程 |
| Dataset Decomposition: Variable Sequence Length Curriculum | NeurIPS 2024 | 变长课程可降低长文训练成本 | 路线图：短→长序列课程训练 |
| MiniCPM-SALA: Hybridizing Sparse and Linear Attention | arXiv:2602.11761 | 稀疏+线性混合注意力降长文成本 | 路线图：80M 结构消融候选 |
| Long-Context LM with Parallel Context Encoding | ACL 2024 | 并行编码分块再融合 | 路线图：分块编码器+适配器 |
| Scaling Context, Not Parameters: Compact 7B for Long-Context | arXiv:2505.08651 | 小模型可通过数据/配方获得长文能力 | 路线图：7B 档长文训练参考 |
| Reformer / Longformer | ICLR 2020 / arXiv:2004.05150 | LSH/滑动窗口稀疏注意力 | 经典结构参考，不在本轮改主结构 |

## 二、本轮实际落地

1. `amika_ng/model_governance/long_context.py`
   - `chunk_text()`：按段落/句子边界切块，保留重叠、起止偏移、chunk_id；修复尾部短块丢失问题。
   - `LongContextStore`：多文档切块索引、词法检索、`build_context()` 生成带引用片段编号的上下文；最相关片段放开头和结尾（第 2 相关放末尾）以缓解 lost-in-the-middle；超预算调用 `extractive_compress()` 做查询聚焦抽取式压缩。
   - `allocate_context_budget()`：按 80M 默认 `max_seq=1024` 计算查询/系统/回答预留后的片段预算。
   - `rope_scaling_plan()`：给出位置插值 `rope_factor` 建议，并声明必须通过长文门禁。
   - `evaluate_long_context()`：受控深度扫描自测（0/25/50/75/100% 深度各放唯一事实），验证检索上下文命中与预算遵守。
2. `（旧 PyTorch Transformer 实现，已清理）`
   - `TorchLM` 新增 `rope_factor` 配置，`_rope_tables()` 按位置插值缩放位置索引；导出/加载 npz 时保留该配置；默认 1.0 不改变现有权重行为。
3. 门禁接入
   - `scripts/80m_gate.py` 新增 `--long-context-report`，校验报告 kind、`passed`、`recall>=0.90`。
   - `amika_ng/model_governance/self_upgrade.py` 新增 `long_context_recall_min=0.90` 门禁与失败动作 `long_context_extension`。
4. 测试
   - `tests/test_long_context.py`：7 项通过。
   - 联合回归：`tests.test_long_context` + `tests.test_self_upgrade_hallucination` + `tests.test_permanent_memory_bridge` + `tests.test_permanent_memory` 共 27 项通过；旧 `test_chat_memory_recall_mode` / `test_chat_memory_time_decay` 4 项通过；`test_memory_usage_rerank` 4 项通过；`scripts/audit_architecture.py` OK（外部 ML 框架违规 0、跨层违规 0）。

## 三、真实边界与下一步

- 当前超长文能力是**模型外的切块检索/压缩/预算管线 + 长文门禁 + RoPE 缩放配置**，不是 80M 权重已原生支持 1024+ 长文的声明；`evaluate_long_context()` 是受控合成深度扫描，不能当作 RULER / NoLiMa / BABILong 成绩。
- 本轮没有在真实长文训练集上继续训练 80M，也没有跑 80M 权重在 `rope_factor>1` 下的困惑度/生成验收；上线前必须提供真实长文报告并通过 `80m_gate.py --long-context-report`。
- 下一步：构造短→长序列课程与 LIFT 式长输入微调数据；用 `rope_scaling_plan` 做位置插值消融；接入 RULER/NoLiMa 格式评测；把 `LongContextStore` 与永久记忆、行业多模态上下文统一到网关上下文编排器。

## 四、来源链接

- https://arxiv.org/pdf/2503.13299v2
- https://proceedings.iclr.cc/paper_files/paper/2024/file/874a4d89f2d04b4bcf9a2c19545cf040-Paper-Conference.pdf
- https://icml.cc/media/icml-2024/Slides/34166.pdf
- https://www.arxiv.org/pdf/2602.05258
- https://arxiv.org/pdf/2611.37952
- https://aclanthology.org/2024.findings-acl.252.pdf
- https://arxiv.org/pdf/2504.08719
- https://arxiv.org/pdf/2502.17129
- https://export.arxiv.org/pdf/2409.13385
- https://aclanthology.org/2025.findings-acl.800.pdf
- https://papers.nips.cc/paper_files/paper/2024/file/c5cf13bfd3762821ef7607e63ee90075-Paper-Conference.pdf
- https://arxiv.org/pdf/2407.08892
- https://preview.aclanthology.org/bulk-verify-all/2024.emnlp-industry.66.pdf
- https://arxiv.org/pdf/2502.11444
- https://arxiv.org/pdf/2404.06654
- https://arxiv.org/pdf/2502.05167
- https://papers.nips.cc/paper_files/paper/2024/file/c0d62e70dbc659cc9bd44cbcf1cb652f-Paper-Datasets_and_Benchmarks_Track.pdf
- https://preview.aclanthology.org/evt-to-venues/2025.emnlp-main.1497.pdf
- https://arxiv.org/pdf/2503.00353
- https://proceedings.iclr.cc/paper_files/paper/2025/file/acfcb9e8f066f14cab7368e07cfab5be-Paper-Conference.pdf
- https://papers.nips.cc/paper_files/paper/2024/file/71c3451f6cd6a4f82bb822db25cea4fd-Paper-Conference.pdf
- https://arxiv.org/pdf/2412.18860
- https://arxiv.org/pdf/2502.14644
- https://preview.aclanthology.org/ingest-jclib/2024.naacl-long.260.pdf
- https://papers.nips.cc/paper_files/paper/2024/file/3f9bf45ea04c98ad7cb857f951f499e2-Paper-Conference.pdf
- https://www.arxiv.org/pdf/2602.11761
- https://aclanthology.org/anthology-files/pdf/acl/2024.acl-long.142.pdf
- https://arxiv.org/pdf/2505.08651
- https://arxiv.org/pdf/2004.05150
- https://arxiv.org/pdf/2001.04451
