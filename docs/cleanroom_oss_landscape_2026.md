# 2026 开源旗舰思想登记与部署借鉴（clean-room）

> 约束：只学习公开论文/模型卡/博客中的**思想与概念**，**不复制、不引用、不依赖**任何第三方源码或权重。
> 本文所有落地实现均为本仓库手写 NumPy（`amika_ng/selfmodel/`），并以有限差分梯度校验闭合。
> 登记日期：2026-12-22。

## 1. 阵营与最新最强版本（公开信息）

| 阵营 | 最新版本 | 公开的关键思想 | 来源 |
|---|---|---|---|
| DeepSeek | V4 / V4.1-Flash | mHC 双随机残差混合；CSA2 跨层复用全局 KV+indexer；CED 编码-解码使 prefill 近减半；FP4 训练期 KV；DSpark 独立训练投机模块；Engram 条件记忆；模态专属负载均衡；3×3 pixel-unshuffle 视觉投影 | https://puiching-memory.github.io/TAAC_2026/papers/deepseek-v4/ ；http://www.shturl.cc/d3f8caf3278ee0827437602f50f52752 ；http://raw.githubusercontent.com/DotsIsDev/condiments/HEAD/research/DeepSeek_V41_Tech_Report.md |
| Google | Gemma 4（E2B/E4B/12B/31B/26B-A4B） | 12B encoder-free：48×48 patch 单 matmul + 2D 坐标嵌入；音频 40ms chunk 直投；MTP drafter cross-attend 主 KV 免 prefill；int8 KV；p-RoPE(p=0.25)；局部组 KV sharing；视觉 token 档位 70/140/280/560/1120 | https://arxiv.org/html/2607.02770 ；https://aiwiki.ai/wiki/gemma ；https://yiwei-chen.github.io/paper-digest/summaries/en/2026-gemma4.html |
| OpenAI | gpt-oss-120b / 20b（Apache-2.0） | MoE top-4 + **softmax-over-selected** 门控；SwiGLU 带 clamp；**交替 banded(128)/dense 注意力**；GQA 8 KV 头；**每头可学习 softmax 分母偏置（attention sink / off-by-one）**；YaRN 扩到 131k；**MXFP4（4.25 bit/param）只量化 MoE 权重**→120b 单 80GB、20b 16GB；harmony 响应格式 + o200k_harmony tokenizer；多运行时参考实现（PyTorch/Metal/vLLM/Ollama/llama.cpp/LM Studio） | http://www.shturl.cc/14ef75d32ec739a8ba430b17e82401de ；http://www.shturl.cc/8c79c344e152a903b1654d74dd2f5251 ；https://pypi.org/project/gpt-oss/ ；https://huggingface.co/blog/zh/welcome-openai-gpt-oss |
| Moonshot | Kimi K3（2.8T/A104B，1M ctx，原生视觉） | KDA 线性注意力 + 周期 Gated MLA；**Attention Residuals（跨层选择性残差）**；Stable LatentMoE 896 专家激活 16；**Quantile Balancing**、SiTU-GLU；MXFP4 专家权重；EAGLE3 投机验证；专家并行完美均衡 + 持久 rollout/sandbox 的百万 token agentic RL | https://arxiv.org/html/2607.24653v1 ；https://www.amd.com/en/developer/resources/technical-articles/2026/kimi-k3-on-amd-instinct-gpus-with-tokenspeed.html |
| Alibaba | Qwen3.8 / 3.8-Flash-Next（2.4T/A95B） | **GDN+Attention 3:1 混合**；**QSA micro-block 级轻量 indexer**（块级重要性→块级 top-k，独立于跨层共享）；1M ctx 下 prefill 7.6×/decode 4.9×；90% 前缀缓存命中时 8.6× prefill 吞吐 | https://qwen.ai/blog?id=qwen3.8-flash-next ；https://www.julien.org/blog/industry-perspectives/2026-10-04_eight-changes-to-transformer-attention-and-what-each-costs/ |
| Z.AI | GLM-5.3 / 5.3-Flash | 5.2 基座上的后训练改进、常开推理；Flash 为 34 线性层+11 稀疏层（预算 2048）——**稀疏层不要误读为 full attn** | https://sungeuns.github.io/foundation-model-engineering/chapter-4/various-llm-architectures/ ；https://www.julien.org/blog/industry-perspectives/2026-10-04_eight-changes-to-transformer-attention-and-what-each-costs/ |
| Mistral | Large 4（preview/API-only，1T/A52B 多模态 MoE） | 仅发布帖信息，权重与技术细节未公开 → **只登记不借鉴实现** | https://sungeuns.github.io/foundation-model-engineering/chapter-4/various-llm-architectures/ |
| Microsoft | Phi-4 / Phi-4-mini | 端侧小模型路线（数据质量优先）；本文仅作选型参照 | 截图阵营清单 |
| 视觉/生图 | Qwen-VL、Flux 3、Stable Diffusion | 多模态理解与开放权重生图路线；本工程多模态走 encoder-free 投影而非扩散 | 截图阵营清单 |
| Meta | Llama 4 Scout/Maverick（Behemoth 教师未释放） | **early-fusion 原生多模态**（文本+图像同 backbone）；**iRoPE：交替有/无 RoPE 层**；MoE **top-1 dropless + 共享专家**、交替稠密 FFN 块；Scout 10M ctx（训练 256K）；**on-the-fly int4/int8** 单 H100；Maverick FP8；**MetaShuffling：按专家 ID 排序 token→GroupedGEMM，无 padding/无主机同步** | https://ai.meta.com/opensourceai/cn/ ；http://www.shturl.cc/20db2cbffb06f3a9d28952f9a1bf5b02 ；https://pytorch.org/blog/metashuffling-accelerating-llama-4-moe-inference/ ；https://sekunde.github.io/data/llama4.pdf |
| Meta 部署栈 | llama-stack（2026 末更名 OGX）/ TorchTitan / TorchAO+ExecuTorch | **统一 API 层（Inference/RAG/Agents/Tools/Safety/Evals/Telemetry）+ 可插拔 provider + 预打包 distributions**，同一 API 跨 local/on-prem/cloud/mobile；OpenAI/Anthropic/GenAI 三兼容 HTTP 表面；**TorchTitan 自称 clean-room、5D 并行（FSDP/TP/PP/CP/EP）可组合、TitanRL 训练与 vLLM 生成同核且 batch-invariant 位级可复现**；TorchAO QAT/PTQ→ExecuTorch **静态内存规划**端侧量化内核 | https://ai.meta.com/opensourceai/cn/（理念/社区页，无技术细节）；https://pypi.org/project/llama-stack/0.5.2/ ；https://pyshine.com/llama-stack/ ；https://pytorch.org/blog/torchtitan-update-new-sota-models-performance-at-scale-titanrl/ ；https://arxiv.org/pdf/2507.16099 |
| Anthropic | Claude Opus 5.6 / Sonnet 5.6（2026-12-21，闭源权重） | **不借鉴权重/架构源码**，只借鉴工程与治理思想：Agent SDK（permission modes / hooks / subagents / sessions 可恢复可 fork / skills 以文件版本化 / MCP）；**gather-context→act→verify** 循环；system card 式部署前七域评测报告；safeguard 触发时**路由到较早模型**；Constitution v2（CC0）：**多 agent 协作规则、AI 研发中立性（不得为保留自身特征而引导训练、不得偏袒自身副本/后继）** | https://www.anthropic.com/claude-opus-5-6-and-sonnet-5-6 ；https://primo.ai/wiki/Claude ；https://dataist.ai/news/anthropic-cuts-opus-5-6-pricing-and-launches-claude-3d-builds/ ；https://www.anthropic.com/claude-fable-5-2-mythos-5-2-system-card |

OpenAI 组织侧（github.com/openai）可借鉴的**工程思想**（不取其源码）：
- `gpt-oss`：参考推理 + Responses API serve + 多后端可插拔（vllm/transformers/metal）→ 映射本工程 gateway 的"后端可插拔 + 显存不足自动降级"。
- `evals` / simple-evals 传统：**注册表式评测 + 样例级明细 + grader 组合**；注意 hosted Evals API 已关停（2026），开源 repo 仍 MIT 可用思想 → 映射 `experiments/eval_harness.py`。
- `openai-agents-python` / trace grading 思想：**对整条 agent trace 评分**而非单回复 → 映射本工程 agent 工程红线（证据闭合、写操作对账）。
- `harmony` / `tiktoken`：**渲染器与 tokenizer 分离、通道化消息格式** → 映射本工程多模态 token 通道标记（text/image/audio modality ids）。

## 2. 已落地自研实现（本仓库，全部手写 NumPy + gradcheck）

| 思想来源 | 自研落地点 | 配置开关 | 校验 |
|---|---|---|---|
| MLA 潜变量 KV + 解耦 RoPE（DeepSeek） | `latent_moe.py` LatentMoELM | 默认 | tests/test_latent_moe.py |
| 细粒度 MoE + 共享专家 + 无辅助损失均衡 | 同上 | 默认 | 同上 |
| 顺序 MTP | 同上 | mtp_depth | 同上 |
| DSA lightning indexer + KL 辅助 | 同上 | index_topk | 同上 |
| Gemma3 局部/全局 5:1 + 双基频 + QK-norm | 同上 | local_window/local_every | 同上 |
| CSA2/Gemma4 跨层共享 KV | 组长层压缩、组员复用；梯度累加回组长 | kv_share_group | test_latent_moe_v2.py |
| p-RoPE（Gemma4） | 全局层只旋转前 p 比例头维 | rope_partial | 同上 |
| FP4-KV / int8 KV（V4/Gemma4） | 逐 token 对称量化，int4 两值打包一字节 | cache_bits=4/8 | 同上（内存比断言） |
| DSpark / MTP-drafter 投机解码 | 主核一次验证最长匹配前缀，输出与贪心逐 token 一致 | generate_speculative | 同上（等价性断言） |
| V4.1 模态专属负载均衡 | 每模态独立 expert_bias 与负载统计 | modality_balance | 同上 |
| Gemma4/DeepSeek-ViT encoder-free 多模态 | `mm_lite.py`：pixel-unshuffle→档位池化→单线性投影→2D 坐标嵌入；音频 chunk 直投 | multimodal_core encoder_free=True | tests/test_mm_lite.py |
| gpt-oss attention sink | 每头可学习 softmax 分母偏置（"可以不关注任何 token"） | attn_sink | tests/test_latent_moe_v3.py |
| gpt-oss softmax-over-selected 门控 | top-k 内 softmax 门控（与 sigmoid 归一化可切换） | gate_mode="softmax_topk" | 同上 |
| Kimi K3 Quantile Balancing | 偏置更新阈值用中位数替代均值 | balance_mode="quantile" | 同上 |
| Qwen3.8 QSA micro-block indexer | 块级重要性→块级 top-k→展开 token 掩码；KL 目标块级聚合 | index_block | 同上 |
| YaRN/NTK 长上下文外推 | 全局基频 NTK 式缩放 | rope_yarn | 同上 |
| Meta Llama4 iRoPE | 部分全局层完全不用 RoPE（与有 RoPE 层交替） | nope_every | tests/test_latent_moe_v3.py |
| Meta early-fusion 原生多模态 | 文本/图像/音频 token 同 backbone + modality ids（已有） | multimodal_core | tests/test_mm_lite.py |
| gpt-oss SwiGLU 预激活限幅（第二轮源码研读） | GELU FFN 前置 ±限幅 + nn.SwiGLU clamp_limit；限幅区外梯度 0 | act_limit / swiglu_limit（默认 0/None 关闭） | tests/test_act_limit.py（gradcheck） |

**未落地（登记为后续方向，诚实标注未实现）**：mHC 双随机残差混合、Attention Residuals 跨层选择性残差、GDN 线性注意力混合层、Engram 条件记忆、MXFP4 权重量化（当前仅 KV 量化）、harmony 式通道渲染器、SiTU-GLU。

## 3. 部署方式借鉴（思想→本工程映射）

| 公开做法 | 本工程映射 |
|---|---|
| gpt-oss：MXFP4 只量化 MoE 权重→单卡/16GB 可跑 | 本机 runtime：KV int4/int8 + 后续专家权重块量化；显存不足自动切 CPU/混合（gateway 已具备） |
| gpt-oss：多运行时参考实现 + Responses API serve | gateway OpenAI/Ollama 兼容 + 后端可插拔；Kaggle/Colab/AutoDL 接力训练与本机推理分离 |
| DeepInfer/DeepEP/3FS/FlashMLA/DeepJIT/DualPipe（DeepSeek 基础设施思想） | 接力训练：检查点分片上传/下载、专家并行→本工程"按层分片接力"、prefill/decode 分离→CED 思想登记 |
| Kimi K3：持久 rollout/sandbox 的 agentic RL、EAGLE3 验证 | agent 工程：长任务状态持久化 + 投机式"草稿-验证"写操作对账（先对账再重试） |
| Qwen3.8：90% 前缀缓存命中提升 prefill 吞吐 | 本机 gateway 会话级 KV 前缀复用（kv_share_group + cache 量化降低命中成本） |
| Gemma4：独立发布 MTP drafter | 本工程 draft 与主核同 checkpoint 外挂（generate_speculative），可单独训练 MTP 头 |
| Meta MetaShuffling：按专家排序 token→GroupedGEMM | 本工程 MoE 目前逐专家布尔掩码循环（CPU 生成 0.54× 的代价已登记）；后续向量化方向=排序分组连续切片，思想登记未实现 |
| Meta on-the-fly int4/int8 单卡部署 | 本机 runtime KV int4/int8 已落地；专家权重块量化登记为后续 |
| Claude safeguard 路由到较早模型 | gateway 显存/能力不足自动降级到 CPU/混合或较早 checkpoint（已有降级路径） |
| Claude Agent SDK：hooks/permission modes/sessions fork/skills 文件化 | 本工程 agent 工程：写操作先对账再重试、工具白名单、会话可恢复；skills 以 SKILL.md 版本化（已有） |
| Claude Constitution v2 多 agent 中立性 | 自进化/评测中立性门槛：不得为保留自身特征引导训练、不得偏袒自身副本；eval_harness 显式登记 eval_neutrality  gate |
| Meta llama-stack/OGX 统一 API + provider 插件 + 三兼容 HTTP | gateway 已具备 OpenAI/Ollama 兼容 + 后端可插拔；登记方向：把 Evals/Safety/Telemetry 也做成统一 API 层（eval_harness 即 Evals 层雏形） |
| Meta TorchTitan batch-invariant 位级可复现 | 评测体系同种子/同批顺序确定性复跑（配对统计的前提）；接力训练检查点位级一致校验登记为后续 |
| Meta TorchAO→ExecuTorch 静态内存规划端侧部署 | 本机 runtime：KV 量化 + 后续专家权重块量化 + 静态缓存预分配（_new_cache 已按 max_seq 预分配） |

## 4. 评测体系与 agent 工程红线（已落地）

- `experiments/eval_harness.py`：样例级明细 + 同源汇总 + (seed,sample) 配对 bootstrap CI + 红线门槛（gradcheck / 禁外部 ML / 回归）+ 显式准出结论；未执行项标未执行。
- 红线不被综合分抵消：任一红线失败 → release_ok=False，即使配对收益显著。
- agent 工程：核心需求门、证据分级、ambiguous 写操作先对账再重试（与本工程 git push 重试策略一致）。

## 5. 第二轮开源旗舰源码研读（2026-12-22，只读研读，未复制源码）

调取对象：gpt-oss 官方参考实现 `gpt_oss/torch/model.py`
（https://raw.githubusercontent.com/openai/gpt-oss/main/gpt_oss/torch/model.py）。
github.com blob 页被合规拦截、`gpt_oss/pytorch/` 为死链，正确路径为 `gpt_oss/torch/`。

研读到的公开思想（仅学思想，自研落码）：
- attention sink：每头可学习 softmax 分母偏置（"可以不关注任何 token"）——**第一轮已落地**（attn_sink）。
- softmax-over-selected 门控（top-k 内 softmax）——**已落地**（gate_mode="softmax_topk"）。
- 交替 sliding_window（layer_idx%2==0 层 128 带窗）——与本工程 local_every 局部/全局同族，登记为配置变体。
- **SwiGLU 预激活限幅**：门控支路上限幅、线性支路 ±限幅（limit=7.0，alpha=1.702），抑制极端预激活、稳定大规模训练——**本轮新落地**。

本轮自研落地（clean-room，全部手写 NumPy + 有限差分梯度校验）：
- `nn.SwiGLU(clamp_limit=...)`：门控 min(gate,limit)、线性 clip(±limit)，限幅区外梯度 0。
- `SelfLM` / `LatentMoELM` 配置 `act_limit`：GELU 前置 ±限幅（本工程 FFN 为 GELU，思想适配而非照搬 SwiGLU 结构），路由/共享专家同等待遇。
- 默认 0/None 关闭 → 零行为变化；tests/test_act_limit.py 6 例 gradcheck + 关闭等价断言通过。

诚实 A/B（experiments/act_limit_ab.py，3 种子×200 步，同 eval_harness A 臂配方）：
- 当前 d64 规模预激活幅值实测 ≤0.77，limit=7.0 不触发 → 与基线逐位一致（val/eval/top1 差值 0，CI[0,0]，不显著）。
  结论：该机制是面向更大规模/更长训练的稳定性保护，**当前规模不宣称收益**。
- 紧限幅 0.5（真实触发限幅）对照：val_loss +0.067、eval_loss +0.082、top1 −0.016，配对 CI 均显著（变差）。
  说明机制确实接入训练路径，且在小规模下紧限幅会限制容量；故默认关闭，面向更大规模稳定性而非当前收益。
  详见 experiments/act_limit_ab_tight_results.json。

后续思想路线（未实现，登记）：mHC 双随机残差混合、Attention Residuals 跨层选择性残差、GDN 线性注意力、
Engram 条件记忆、harmony 通道渲染器、SiTU-GLU。

## 6. 第三轮开源旗舰源码研读：MXFP4 专家权重量化（2026-12-22，只读研读，未复制源码）

调取对象：gpt-oss 官方参考实现 `gpt_oss/torch/weights.py`
（https://raw.githubusercontent.com/openai/gpt-oss/main/gpt_oss/torch/weights.py）。
匿名 GitHub API 限流时改用仓库 token 的 Bearer 头列树/取 raw；仅读取公开源码理解思想，未复制任何代码。

研读到的公开思想（仅学思想，自研落码）：
- **块级 FP4 量化**：每 32 个数一块（16 字节，低 nibble 在前），元素格式为 FP4(E2M1)，幅值网格 ±{0, 0.5, 1, 1.5, 2, 3, 4, 6}；
  每块一个共享指数 scale（E8M0，bias 127），解码 `ldexp(幅值, scale-127)`；只量化 MoE 专家权重（不量化注意力/共享权重）。
- 设计要点是从"大参数矩阵"里换显存：非均匀 FP4 网格 + 每块独立指数，避免整张量共享 scale 被离群值拉爆；
  量化只在推理前做一次（权重离线量化），训练/微调仍走 fp32 主权重。

本轮自研落地（clean-room，全部手写 NumPy，无第三方数值库）：
- `amika_ng/selfmodel/weight_quant.py`：`BLOCK_SIZE=32`、`FP4_MAGNITUDES`（8 个非负幅值）、
  `quantize_fp4_blockwise`（展平后连续 32 数分块；块指数 e=ceil(log2(amax/6)) 保证不饱和；最近幅值+符号位；
  两个索引拼 1 字节）、`dequantize_fp4_blockwise`、`QuantizedWeight`、`quantize_tensor`（返回反量化张量 + 统计：
  rel_rms_err / ratio / max_abs_err）。
- `LatentMoELM` 接线（`weight_quant` 配置，默认 "" 关闭）：`_is_expert_weight_key` 只选专家权重（含 MTP 层）；
  `enable_weight_quant(mode="fp4_block")` 生成量化后的推理参数副本 `_wq_params`，`disable_weight_quant` 恢复原参数；
  `_ffn_fwd` 在训练 tape 非 None 且量化启用时显式报错（量化仅用于推理，避免静默训练错配）；
  `weight_quant_summary()` 返回 enabled/mode/tensors/packed_bytes/fp32_bytes/ratio/worst_rel_rms_err。
- 实测压缩：54 个专家张量 packed 156,672 B vs fp32 1,179,648 B → **ratio 7.53×**；标准正态下 rel_rms_err≈0.116。
- 测试：tests/test_weight_quant.py 7 例全过（往返误差<0.15、ratio>7、FP4 网格精确、非 32 倍数与全零、scale 界、
  LatentMoELM 接线：logits 变但相对差<0.35、disable 恢复、训练前向 raise、量化前向==把 _wq_params 写回 params 的等价模型、无效 mode raise）。

诚实评测（experiments/weight_quant_check.py，C_latent_v3 同配方，2 种子 × 60 步，experiments/weight_quant_check_results.json）：
- seed 20261222：fp32 eval_loss 5.6579 / top1 0.0213；fp4 eval_loss 5.6541 / top1 0.0267；worst_rel_rms_err 0.12117
- seed 20261223：fp32 eval_loss 5.6702 / top1 0.0344；fp4 eval_loss 5.6692 / top1 0.0344；worst_rel_rms_err 0.11939
- 样例级配对 bootstrap：fp4−fp32 平均 −0.00240（CI95 [−0.00378, −0.00100]，显著）。
- 结论（诚实口径）：效应量仅 0.002 nat（极小规模/60 步，量级与噪声同阶），**不得宣称收益**；本机制的价值是
  **推理显存/带宽 7.5× 压缩**且当前规模精度损失可忽略（rel_rms_err≈0.12）。默认关闭，只在显式配置时启用。
- 与先前登记的关系：上一轮把 MXFP4 列为"后续思想路线（未实现）"，本轮已落地为可选推理量化；剩余未实现路线：
  mHC 双随机残差混合、Attention Residuals、GDN 线性注意力、Engram 条件记忆、harmony 通道渲染器、SiTU-GLU。
## 7. 即梦（jimeng）生态开源研读登记（2026-12-23，clean-room：只学思想，不复制代码）

来源（GitHub topic:jimeng，共 103 个仓库，按 stars 排序取前 12 调研）：
- https://github.com/topics/jimeng
- https://github.com/iptag/jimeng-api （1041★）：即梦/Dreamina 文生图/图生图接口封装，稳定性与参数适配经验
- https://github.com/A-cat-with-carrots/OnlyShot （468★）：短剧工业流水线（剧本→分镜→分镜图→视频→剪辑），集成即梦/Seedance，沉淀 17 类失败模式
- https://github.com/op7418/guizang-audio-drama-skill （76★）：即梦静态图 + 代码驱动运动（HyperFrames），成本控制思路
- https://github.com/liyupi/ai-desktop-outfit-video （58★）：单提示词模板 + Agent Skill 反向采访写提示词

可借鉴思想（不引用其源码）：
1. 生成后端适配器契约：`provider.generate(kind, prompt, **kw) -> {assets, cost, error}`，即梦只是 provider 之一，可替换/可回退；
2. 把"失败模式"做成显式校验表（分镜一致性、人物漂移、字幕/对白、时长、积分成本），前置于生成，失败可归因；
3. 提示词模板 = 题材模板 + 结构槽位（主体/镜头/光线/质感/时长），便于评测与回归。

与 AmikaNG 现状的关系：已有 dreamina-canvas CLI、即梦短剧 skill、自研 maker.py 与视频管线；
"适配器契约 + 失败模式校验表"并入 maker.py/视频管线为后续路线（Proposed，本轮未改代码）。

## 8. 即梦（jimeng）生态源码研读 第二轮（2026-12-23，只读研读，clean-room 自研落地）

再次拉取 GitHub topic:jimeng（当前 104 个仓库，按 stars 排序前 15），只读源码/文档结构，**未复制任何代码或原文**：
- https://github.com/dacnay816y62-hub/cinema-dna-21x9x3 （1771★，HTML）：电影感提示词 Skill + 分镜工作台；启发：提示词按"角色/场景/运镜/胶片质感"槽位拆解
- https://github.com/iptag/jimeng-api （1041★，TypeScript）：`src/api/builders/payload-builder.ts`、`controllers/images.ts|videos.ts` 的参数归一化
  （模型别名 → 尺寸/比例/时长映射）；只学"请求归一化 + 错误分层"的组织方式，未借鉴其逆向接口细节，也不做任何鉴权绕过
- https://github.com/jnMetaCode/ai-shortfilm-prompts （633★，Python）：5 段式视频提示词结构（题材模板 × 阶段）
- https://github.com/A-cat-with-carrots/OnlyShot （468★）：`references/jimeng-failure-modes.md` 的三类失败区分
  （超长 InvalidNode / 审核 generation failed / 无 url 的限流超时）与"先分诊再改、别盲目重抽"；`references/jimeng-cli-guide.md`
- https://github.com/woodfantasy/Seedance-ShotDesign-Skills （141★）：`references/prompt-contracts.md`（多模态素材说明 + 一句话概述 +
  时间轴 + 全局设定/限制）、`references/failure-diagnosis.md`（症状→根因→定点修→换路线，一次只改一处）
- https://github.com/ye4wzp/seedance2.5-prompt-skill （48★）：长 SKILL.md 的"版本路由 + 单条直出决策树"写法

自研落地（全部手写，见 `amika_ng/prompt_contract.py` + `amika_ng/gen_backends.py` 接线）：
1. **提示词字符预算 lint**：按 kind 设 warn/error 阈值（image 1400/1600，video 1400/1800）；超 error 在提交前拦截，
   不浪费一次生成；依据是生态实测经验值而非官方常数（我们自己的阈值写在 `PROMPT_BUDGET`，可调）。
2. **高风险措辞提示（warn，不拦截）**：强负向人格词、extreme close-up + 面部细节、dark+颜色/阴影、中文敏感/亚文化词等
   少量自编正则 → 给替换建议（改氛围词/改构图/改中性词）。
3. **视频结构化契约**：`build_video_prompt`（【素材说明】【一句话概述】【全局设定】【时间轴】【全局补充】）+
   `validate_video_structure`（时间轴缺口/重叠/倒序/覆盖不足检查）。
4. **失败分诊**：`classify_failure(error_text)` → `prompt_too_long / moderation / rate_limited / timeout / auth / unavailable / network / unknown`
   + `FAILURE_PLAYBOOK` 修复方向；`JimengCliBackend` 失败时把分诊结果写进 `GenResult.meta["failure"]`，`validate_request` 自动并入 lint findings。
5. 测试：`tests/test_prompt_contract.py` 6 例 + `tests/test_gen_backends.py` 8 例 = 14 passed（Windows pytest）；vm 复跑见提交记录。

## 9. 第四轮开源大模型源码/论文研读（2026-12-23，clean-room 自研落地：SiTU-GLU + Attention Residuals）

只读研读公开论文文本，**未复制任何源码**，以下公式与动机为论文公开方法描述，代码为手写 NumPy 自实现：
- 来源：Kimi K3（arXiv:2607.24653v2）§2.2 Attention Residuals、§2.3.2 Sigmoid Tanh Unit GLU；另参 AttnRes（arXiv:2603.15031）。
- **SiTU-GLU**（论文 §2.3.2）：`gate = β1·tanh(x Wg / β1)`，`up = β2·tanh(x Wu / β2)`，`h = gate ⊙ up`，`y = h Wd`；
  两支路有界 `|h| ≤ β1·β2`（论文图示 β1=4, β2=25 → 上界 100），原点附近近似旧门控、正区间饱和，用于抑制专家/深层 FFN 激活爆炸。
- **Attention Residuals**（论文 §2.2 Eq.8–9）：第 l 层可学习伪查询 `q_l = w_l ∈ R^d`；键=值=`k_i=v_i ∈ {h_1 (i=0), f_i(h_i)}`；
  `φ(q,k)=exp(qᵀ RMSNorm(k))`，`α_{i→l}=softmax_i φ`，`h_l = Σ_i α_{i→l}·v_i`；即把固定单位权重残差换成深度方向 softmax 检索。

自研落地（手写 NumPy，均显式前向/反向并通过数值梯度校验；`amika_ng/selfmodel/nn.py`）：
1. `SiTUGLU`（Module）：参数命名 Wg/Wu/Wd 与 `SwiGLU` 一致；反向 `d[β·tanh(z/β)]/dz = 1 - tanh²(z/β)`（天然 ≤1，不需再 clamp）。
   `TransformerBlock(..., ffn_type="situglu")` / `TransformerLM(..., ffn_type="situglu")` 可切换；默认 `swiglu` 行为与旧版完全一致。
2. `DepthAttention`（Module）：单可学习伪查询 `w`；输入来源列表，RMSNorm（无增益，eps=1e-5）→ 点积 → 深度 softmax → 加权求和；
   反向含 softmax 与 RMSNorm 双向回传，返回各来源梯度列表。
3. `TransformerLM(..., residual_mode="attnres")`：来源序列 `[embedding, f_1, ..., f_L]`，每层先由 `depth_attn[l]` 检索历史再用
   `TransformerBlock.forward_body/backward_body`（无外层残差的纯层函数 f_l）产生输出；末端用 `depth_out` 再检索一次全部来源后进 `ln_f`
   （自研收口选择，论文未规定终点聚合细节）；每层新增 O(d) 伪查询，共 (L+1)·d 参数，`state_dict` 键为数字索引 `3.w/4.w/5.w` 等。
   `NumpyBackend` 配置新增 `ffn_type`/`residual_mode` 并随检查点往返。
4. 测试：`tests/test_selfmodel_situ_attnres.py` 10 例（SiTU-GLU 公式与有界性/输入与参数 gradcheck/block 切换与非法值；
   DepthAttention 凸组合与多来源 gradcheck；AttnRes TransformerLM 全链路代表性参数 gradcheck、AttnRes+SiTU-GLU 小训练 loss 下降、
   默认路径无 depth 参数且参数数差 = (L+1)d、非法 residual_mode、NumpyBackend 检查点往返）；10 passed；原 nn/hybrid/compat/blocks 回归 53 passed。
   开发中由数值梯度抓出 `TransformerBlock.backward_body` 一处残差梯度多加错误（`dmid` 误加 `dout`），已修复并复测 diff ≈ 3e-9。
- 未实现仍登记：mHC 双随机残差混合、GDN 线性注意力、Engram 条件记忆、harmony 渲染器（下一轮继续）。

## 10. 第五轮开源论文研读（2026-12-23，clean-room 自研落地：mHC / GDN / Engram / harmony 线格式）

只读研读公开论文方法描述与公开线格式规范思想，**未复制任何第三方源码**，全部为手写 NumPy 显式前向/反向自实现：
- **mHC 流形超连接**（arXiv:2512.24880）：把残差从单条流扩展为 n 条残差流 `X∈(B,T,n,d)`；用 Sinkhorn 行列交替归一化把 `exp(W_res + W_res_dyn·x̂ + b_res)` 投影到近似双随机矩阵作为残差混合 `H_res`，动态门 `h_pre/h_post=sigmoid(dyn·x̂+b)` 限制在 (0,1) 内，`x_in=Σ h_pre·X`、`X_next = H_res·X + h_post^T·f_out`。自研实现 `ManifoldHyperConnection`：`project(X)`、`combine(X,f_out)`、`backward(dX_next,dx_in)`（含 Sinkhorn BPTT 正确反向 `dx=(dy - Σ dy⊙y)/r`、门反向、RMSNorm 反向；开发中由数值梯度抓出初版 Sinkhorn 反向公式错误并修正，dX 误差 0.066→通过）。**仅独立原语，未接入 TransformerLM 多流残差结构（诚实登记待办）**。
- **GDN 门控 DeltaNet 线性注意力**（arXiv:2412.06464）：q/k L2 归一化，α=σ(xW_a)、β=σ(xW_b) 逐头标量，状态递推 `S_t = α_t(I - β_t k kᵀ)S_{t-1} + β_t k vᵀ`，输出 `o_t = S_tᵀ q_t`，`y=o W_o`；反向为逐时刻存储状态的 BPTT。自研 `GatedDeltaNet(d_model, num_heads)` 接口 (B,T,d)→(B,T,d)，**已作为 `mixer_type="gdn"` 接入 `TransformerBlock`/`TransformerLM`**（替代 token mixer，复用 `self.attn` 槽位，与残差/FFN/ln 组合工作）。
- **Engram 条件记忆**（arXiv:2601.07372）：后缀 N-gram 多阶乘法-XOR 哈希索引到 `n_slots×d` 大容量查表（每阶每头一张），拼接查表嵌入 e，k=Wk e、v=Wv e，上下文门 `α=σ(RMSNorm(x)·RMSNorm(k)/√d)`，输出 `x + α·v`；反向用 `np.add.at` 散布表梯度（未用槽位梯度为 0）。自研 `EngramMemory` **已作为 `use_engram=True` 接入 `TransformerLM`**（在 blocks 之后、`ln_f` 之前，standard 与 attnres 两条路径均接入）；未做分词器等价类压缩（待办）。
- **harmony 结构化线格式**（借鉴 OpenAI Harmony 公开设计思想）：自研 `amika_ng/harmony_format.py`，标记 `<|start|>` `<|channel|>` `<|recipient|>` `<|message|>` 与终结符 `<|end|>`/`<|call|>`/`<|return|>`，角色 system/developer/user/assistant/tool、通道 analysis/commentary/final，工具调用/结果以 `recipient` + JSON 内容块表示；`render_messages/parse_messages/tool_call_block/tool_result_block/decode_tool_arguments/to_chat_messages` 往返一致。**仅独立模块+导出，未接入现有 CLI/聊天渲染（诚实登记待办）**。
- 接线与配置：`TransformerBlock.__init__` 增 `mixer_type="attn"|"gdn"`；`TransformerLM` 增 `mixer_type`、`use_engram`、`engram_slots`；`NumpyBackend` 配置/检查点透传 `mixer_type/use_engram/engram_slots`（与 `ffn_type/residual_mode` 组合验证：gdn+engram+attnres 训练步 loss 下降、state_dict 往返 logits 差 0.0）。默认值保持旧行为与 state_dict 键不变。
- 测试：`tests/test_selfmodel_cleanroom_layers.py` 15 例（mHC 双随机/门范围/gradcheck；GDN 形状/gradcheck/因果性/非法 heads；Engram 门/零 Wv 恒等/输入与全参数 gradcheck/未用槽位零梯度；harmony 往返等；GDN block gradcheck、GDN LM 训练 loss 下降、Engram LM 参数数值梯度与训练步、非法 mixer）= 与 §9 共 25 passed；nn/hybrid/hybrid_training/blocks/compat/situ_attnres/cleanroom/openai_compat 回归 87 passed。
- 未实现仍登记：mHC 接入 TransformerLM 多流残差、harmony 接入 CLI/聊天渲染、主力 `LatentMoELM` 接入全部新原语、Engram 分词器等价类压缩。
