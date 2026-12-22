# Clean-room 借鉴登记：DeepSeek / Google-Gemini 的优点 → AmikaNG 自研超模

## 0. 原则（硬约束）

- **只学习、借鉴、参考公开思想与优点；不复制、不翻译、不逐行参考、不引用其任何源码。**
  本仓库所有实现均为本工程原创 NumPy 代码；文中对他人工作的提及仅限**公开论文/公开 README 的概念性描述**（给 arXiv 编号或仓库名以便溯源），**不含任何代码片段、伪代码抄录或 API 签名抄录**。
- 借鉴对象：`github.com/deepseek-ai`（47 个公开仓库，2026-12-22 抓取）与 `github.com/google-gemini`（Gemma 开放模型系列，概念取自 Gemma 3 技术报告 arXiv:2503.19786）。
- 落地位置：`amika_ng/selfmodel/latent_moe.py`（新变体 `LatentMoELM`，默认**不**替换主超模 `SelfLM`；配置 `selfmodel.arch="latent_moe"` 时由 `selfmodel/train.py` 选用）。

## 1. DeepSeek 的优点 → 我们的自研落地

| 公开优点（概念） | 思想来源 | 自研落地（本仓库符号） | 收益 |
|---|---|---|---|
| 低秩联合 KV 压缩：缓存潜变量而非全量 K/V | MLA, arXiv:2405.04434 / 2412.19437；FlashMLA 仓库定位 | `kv_latent_dim`、`wdkv/wuk/wuv`；`kv_cache_elems_per_token()=dkv+dr` | 每 token 每层缓存元素数从 `2*d_model` 降到 `dkv+dr`（默认配置 16+8=24 vs 128） |
| 解耦 RoPE 键：压缩潜变量不带位置、位置由独立小键承载 | 同上 | `rope_key_dim`、`wqr/wkr`，注意力分数 = 内容项 + 位置项 | 潜变量可跨位置复用，位置外推不污染压缩表示 |
| 细粒度专家分割 + 共享专家隔离 | DeepSeekMoE, arXiv:2401.06066 | `expert_seg`（把 d_ff 切成小专家）、`n_shared_experts` 恒开 | 路由组合数↑、公共知识不占路由容量 |
| sigmoid 亲和 + 归一化 top-K 门控 | arXiv:2412.19437 | `_ffn_fwd`：`s=sigmoid(h·wr)`，门控值 = 原始 s 归一化 | 专家间非竞争打分，梯度更稳 |
| 无辅助损失负载均衡：偏置只参与 top-K 选择、按批负载 ±gamma | arXiv:2408.15664 | `expert_bias`、`balance_step()`（不产生梯度、去均值） | 不引入均衡辅助损失干扰主损失 |
| 顺序 MTP：多 token 预测保持因果链、共享词表头 | arXiv:2412.19437 §2.2 | `mtp_depth/mtp_lambda`；深度 k 输入 = 深度 k-1 块输出；反向逆序 carry | 训练信号更密；梯度经因果链回传（测试断言 m0 收到 m1 的梯度） |
| 稀疏注意力：lightning indexer 打分 + top-k 选择 + 索引分布向注意力分布对齐 | DeepSelect 仓库定位；DSA 概念（arXiv:2612.01233、vLLM 2025-09-29 博客） | `index_topk/index_heads/index_dim/index_kl_lambda`；共享单键 + ReLU 多头打分 + 加权；KL 辅助损失（目标停梯度） | 长序列主注意力只算 top-k；索引器可训练 |

## 2. Google-Gemini / Gemma 的优点 → 我们的自研落地

| 公开优点（概念） | 思想来源 | 自研落地 | 收益 |
|---|---|---|---|
| 局部滑窗 / 全局注意力 5:1 交错，首层为局部 | Gemma 3 报告 arXiv:2503.19786 | `local_every=5`、`local_window`；`_attn_meta` 按层给掩码 | 仅 1/6 层存全序列 KV，长上下文 KV 内存大降 |
| 局部层低 RoPE 基频、全局层高基频（1e4 / 1e6） | 同上 | `rope_base` / `rope_base_global` 双表 | 局部精细 + 全局长程解耦，利于长度外推 |
| QK-norm 取代 soft-capping 稳定注意力 logits | 同上 | `qk_norm`：q/k 逐头 RMSNorm（`qn_q/qn_k`） | 训练稳定、无需 logits 截断 |
| 蒸馏 + 强后训练配方提升小模型能力 | 同上 | 复用本工程已有 `distill.py` 教师蒸馏管线（路线：把 latent_moe 作为学生接入） | 小模型质量路线，不依赖他人权重 |
| Pan & Scan 自适应视觉窗口（推理期切 crop） | 同上 | 登记为桌宠视觉输入路线（未实现） | 高分辨率/非方图不丢小目标 |

## 3. 系统层优点：登记为云 / 原生算子阶段路线图（本 NumPy 变体不实现）

- **DeepEP**：专家并行通信与计算重叠 → 云端多卡 MoE 阶段的路由通信设计参考。
- **3FS**：面向训练的高吞吐分布式文件系统的检查点/数据加载思路 → 我们接力训练的检查点回收与续训存储设计参考。
- **DeepJIT / TileKernels / FlashMLA**：内核 JIT 与潜变量注意力 kernel 布局 → 自研原生算子（CUDA/CPU SIMD）阶段的算子组织参考。
- **DeepSelect**：top-k 选择 kernel（radix top-k 思路）→ 原生稀疏注意力算子参考。
- **DualPipe / FP8**（V3 报告概念）：流水线气泡压缩与低精度训练 → 云 GPU 阶段 roadmap。
- 以上均**只登记思想**，不引入其代码、不链接其实现。

## 4. 验证证据（本机实跑，2026-12-22）

- `tests/test_latent_moe.py`：**10 通过**。含 float64 中心差分梯度校验（eps=1e-5，判据 |num−ana| ≤ 1e-7 + 2e-3·max(|num|,|ana|)），覆盖：稠密+MTP+QK-norm、稀疏+局部全局+MTP2、无 QK-norm 无 MTP、均衡偏置机制、40 步训练损失下降、KV 缓存比值、5:1 层模式、MTP 因果链梯度、存档/加载/生成一致、主核禁外部 ML 字面量。
  - 稀疏且 `index_kl_lambda>0` 时仅对索引器参数做梯度校验：KL 目标分布停梯度（与公开做法一致），主参数不承担辅助损失梯度；选择掩码离散亦停梯度。
- 训练接线冒烟：`selfmodel.arch="latent_moe"` 6 步训练成功（70,624 参数），`load_model` 正确分派 `LatentMoELM`，`generate` 正常出 4 token。
- 回归：`-k "selfmodel or autoplacement or toolbox_registry or latent_moe"` **311 通过 / 1 跳过**；两处把模块数硬编码为 60 的状态断言改为动态解析（现 62 个主核模块）。
- 开发中修掉的真实梯度缺陷（均已由 gradcheck 闭合）：MTP 主层重复反向、MoE 门控归一化反向公式、共享索引键只对头 0 求梯度、索引器辅助损失漏计 MTP 层、KL 梯度被错误掩码清零、`wproj` 反向方向写反、掩码 nonzero 维数解包错误。

## 5. 已知限制（诚实标注）

- 本变体尚未做大规模训练对照（P1 云接力仍跑 `SelfLM` 配置）；质量收益待接力实验验证。
- 稀疏 top-k 目前为**掩码实现**：打分仍 O(T·Tk)，真正 gather 省算留给原生算子阶段。
- MTP 仅作训练辅助损失，推理期未启用多 token 投机解码。
- 梯度校验为抽样标量校验（每参数数组抽 4–6 个分量），非全分量逐点校验。

## 6. 复验命令

```
python -m pytest tests/test_latent_moe.py -q
python -m pytest tests -q -k "selfmodel or autoplacement or toolbox_registry or latent_moe"
```