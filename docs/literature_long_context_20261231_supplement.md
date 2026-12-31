# 超长文文献补充检索（2026-12-31 网络检索）

本轮在既有文献表之外再检索公开网络，补充以下较新/更系统的来源，均只提取方法思想，不复制源码与权重：

| 文献/来源 | 链接 | 可复用思想 | 对青龙的启发/落地 |
| --- | --- | --- | --- |
| A Comprehensive Survey on Long Context Language Modeling | https://arxiv.org/html/2503.17407v2 | 从数据策略、架构、工作流、训练部署、评测五维系统梳理长文模型；长文也是测试时扩展与 Agent 工作流的基础 | 作为后续 80M/7B 长文路线总框架；本轮先把“数据-管线-评测门禁”闭环做可审计 |
| From Long Context to Selective Memory: A Survey of Memory-Centric Compression for LLMs（2026-10） | https://arxiv.org/html/2610.21165 | 把长文压缩视为推理期记忆管理：区分参与计算的活跃记忆与可存取的休眠记忆，统一写入/卸载/召回/注入/淘汰/巩固/遗忘，并引入预算成本模型 | 与本项目永久记忆五层、LongContextStore 的“检索-压缩-预算”方向一致；下一步把永久记忆和长文片段做统一预算调度 |
| Recursive Language Models（2025-12） | https://arxiv.org/html/2512.24601v1 | 把超长输入当作外部环境，通过代码在 REPL 中查看/切分/递归调用模型，可处理超出窗口两个数量级的输入 | 给“模型外长文管线”提供新范式：后续可让网关把超长文档作为可编程环境，分段递归处理，而非只做一次检索拼接 |
| Compress, Gather, and Recompute: REFORMing Long-Context Processing in Transformers | https://arxiv.org/pdf/2506.01215v1 | 压缩-聚集-重算，仅选高检索头构造上下文表示，NIAH 在 1M token 保持稳定 | 80M 稀疏/高效注意力阶段的结构参考；先登记为路线图，不在本轮改主结构 |
| End-to-End Context Compression at Scale（2026-10） | https://arxiv.org/pdf/2606.09659v2 | 编码器-解码器潜在上下文压缩（1:4/1:8/1:16），面向长程 Agent 按需展开片段 | 路线图：训练小型压缩器接入 80M，当前先用零训练抽取式压缩保证不编造 |
| Activation Beacon（ICLR 2025） | http://playbigdata.ruc.edu.cn/dou/publication/2025_ICLR_Activation_Beacon.pdf | 渐进式激活压缩，短上下文训练可泛化到更长上下文，NIAH 保持细粒度信息 | 路线图：80M 长文继续训练时做激活压缩消融 |

## 补充结论

1. 最新综述共同指向：长文不是单一“扩窗口”，而是数据、位置编码、注意力/压缩、检索与评测的系统工程；本轮已把其中不依赖训练的切块检索、抽取压缩、预算与受控自测落地。
2. “选择性记忆/记忆中心压缩”与项目永久记忆方向一致：下一步应把 `LongContextStore` 的片段、永久记忆条目与多模态行业上下文放进同一个预算调度器，按“是否参与本次推理”分配上下文。
3. 递归语言模型与端到端压缩属于后续训练/编排路线，需要独立实验与门禁，不能用它们冒充当前 80M 权重能力。

> 网络检索依赖公开网页可访问性；以上链接为本次检索返回来源，未逐一离线复现其全部实验。
