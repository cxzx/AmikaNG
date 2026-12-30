# 青龙 80M 生长与训练质量规划 v2（2026-12-30）

> **2026-12-30 后续修正**：本文中的“插入层 wo/w2 置零 + 宽度补零”已被实测证明会形成零梯度死区（训练 600 步后仍 74.77% 参数为零），已替换为小幅非零随机初始化；数据审计也已更新到 `data_audit_v3.json`（18,100 对 / 9,200,365 tokens / end_id=0 / 近重复 1.69%）。最新生长实现与实测见 `docs/80m_t231_architecture_growth.md`；下文保留为当时方案记录，涉及零初始化与旧 4,350 对审计的数字不代表当前状态。

> 定位：在既有 T231/T232/T233/T234 基础上，结合新一轮公开文献与本地实测，对 10M→80M 生长方案、数据课程和质量门禁做一次收敛。  
> 边界：本文是方案与实测审计记录，不代表 80M 已训练或已上线；当前线上仍是 10M v3，80M 候选仍是 `trained=false`。

## 0. 本轮结论摘要

1. **生长初始化已从“补零近似”升级为“近函数保持”**：修正了 RoPE 前半/后半配对映射、RMSNorm 旧维缩放、`wq` 缩放和 RoPE base 调整后，80M 候选在 16 条验证序列 / 1,190 个有效 token 上：
   - 10M NLL `1.952642` → 80M 候选 `1.951493`，差 `-0.001149`（阈值 `<=0.01`）；
   - top-1 一致率 `0.9916`（阈值 `>=0.98`）；
   - 审计脚本 `scripts/80m_growth_audit.py` 判定 `pass`、`lineage_ok=true`。
2. **80M 当前最大瓶颈不是结构，而是数据**：
   - 现有数据仅 `487,448` tokens，对 78.5M 参数约 `0.0062 token/param`；
   - 验证集 5-gram 近似重复率（覆盖率 `>=0.8`）高达 `71.43%`，平均 5-gram 覆盖 `80.43%`，说明当前 val 指标偏乐观；
   - 因此新门禁要求：上线验收前必须做到 `tokens >= 1× params`（约 78.5M tokens）、验证集 5-gram 近重复率 `<=30%`、精确泄露为 0；当前数据不满足，80M 门禁正确失败。
3. **训练路线收敛为“一次结构扩展 + 两阶段数据课程”**：不默认采用 10M→40M→80M 多级结构生长；文献证据显示多阶段渐进并非稳定优于单次扩展，先用一次 10M→80M 扩展 + A/B 两阶段数据课程，实测有收益再考虑多级。
4. **质量门禁补硬项**：80M 必须显式 `trained=true`、`steps>=1200`、无零输出层残留、生成探针过 Wilson 置信下界、旧任务保持率达标、多顺序持续学习报告不敏感、数据审计通过。

## 1. 新检索文献与可落地启发

| 文献/来源 | 可复用思想 | 对青龙 80M 的落地 |
|---|---|---|
| [Masked Structural Growth (arXiv:2305.02869)](https://arxiv.org/pdf/2305.02869) | 跨深度/宽度生长调度与函数保持算子；报告最多 2.2× 预训练加速 | 核对“插入层 wo/w2 置零 + 宽度补零 + 生长后功能对齐”的实现 |
| [Composable Function-Preserving Expansions (arXiv:2308.06103)](https://arxiv.org/pdf/2308.06103) | 可组合的函数保持扩展算子 | 把每次扩展做成可验证算子，记录接口/对齐指标（本轮新增 growth audit） |
| [Staged Training for Transformer LMs (arXiv:2203.06211)](https://arxiv.org/pdf/2203.06211.pdf) | 分阶段容量扩展可省算力，但收益依赖配置与初始化 | 阶段 B 重设 LR 与数据配比，不能直接套用 |
| [Model Family via Progressive Training (arXiv:2504.00623)](https://arxiv.org/html/2504.00623v1) | 小模型扩到更大模型、调整峰值 LR，报告构建模型族总算力约降 25% | 保留 10M/80M 中间模型，阶段间重设 LR 并留档 |
| [Deep Progressive Training (arXiv:2511.04981v2)](https://arxiv.org/html/2511.04981v2) | 150 次实验显示多阶段渐进不一定优于单次扩展；从 0/1 层扩展或只扩展一次更省算力 | **只做一次结构扩展** 10M→80M，不默认加 10M→40M→80M 多级结构生长 |
| [How LR Decay Wastes Your Best Data (ICLR 2026)](https://proceedings.iclr.cc/paper_files/paper/2026/file/ee5f133b91392345087a2ec7e0ed44d1-Paper-Conference.pdf) | 课程顺序与 LR 衰减/高质量数据放置存在交互 | 高质量数据放到 decay 阶段，不在 stable 阶段过早消耗 |
| [Dataset Decomposition: Variable Sequence Length Curriculum (NeurIPS 2024)](https://papers.nips.cc/paper_files/paper/2024/file/3f9bf45ea04c98ad7cb857f951f499e2-Paper-Conference.pdf) | 变长序列课程/按长度分桶降低 padding 浪费 | 阶段 A 长度分桶；阶段 B 重打包到 `max_seq=1024` 后再升长序列配额 |
| [Can Small Training Runs Reliably Guide Data Curation? (arXiv:2512.24503)](https://web3.arxiv.org/pdf/2512.24503) | 小代理模型训练不一定可靠指导数据筛选 | 不只用 10M/短跑代理实验定 80M 数据配方，要用 80M 自身 checkpoint 验证 |
| [Data-centric multi-stage pretraining report (arXiv:2502.02737)](https://arxiv.org/html/2502.02737) | 多阶段数据混合、退火阶段上采样高质量数学/代码、控制重复轮次（约 4–5 epoch 阈值）、按评测瓶颈调配比 | 课程 v2 增加 `max_epochs_before_review=4.0`；数学/代码在 decay/退火阶段上采样；只取方法思想，不搬用外部模型名 |
| [WSD 学习率调度的小模型训练策略（OpenReview）](https://openreview.net/pdf/4d42a839e3a9a8f5de3240905bab31151bff776d.pdf) | Warmup-Stable-Decay 适合持续训练与领域适配 | 80M 用 WSD 替换旧 cosine；A/B 阶段各 600 步，warmup/stable/decay 分段 |
| [小模型课程学习 (arXiv:2501.00522)](https://arxiv.org/html/2501.00522) | 小模型也需要课程与难度顺序，不能只堆数据 | 阶段 A 基础短对话/直接算术，阶段 B 长文/困难算术/论文 |
| [Growing Transformers: Modular Composition and Layer-wise Expansion (arXiv:2507.07129)](https://arxiv.org/html/2507.07129) | 冻结旧块、逐层扩展、只用新块训练可行 | 作为后续低算力备选，不作为当前首选（当前需整体校准） |
| [Curriculum Learning for Small Code LMs (ACL 2024 SRW)](https://aclanthology.org/anthology-files/pdf/acl/orig/2024.acl-srw.34.pdf) | 代码小模型课程形态对照 | 后续代码/工具调用课程参考；当前 80M 首轮不混入未审计代码语料 |

> 以上仅学习公开方法与思想，不复制第三方源码，不在项目代码/注册表引入外部模型名称或品牌清单。

## 2. 生长方案 v2（一次结构扩展）

- **起点**：10M v3（10,067,328 参数，d=384/L=6/H=8/KV=4/ff=1024/seq=320/dh=48）。
- **终点**：80M 候选（78,536,448 参数，d=768/L=12/H=12/KV=6/ff=2048/seq=1024/dh=64）。
- **深度**：中层插入 `layer_map=[0,1,2,3,3,3,3,3,3,3,4,5]`；插入层 4–9 的 `wo/w2` 置零，初始恒等残差。
- **宽度/头维**：按 RoPE 前半/后半配对补零（旧 0–23→新 0–23，旧 24–47→新 32–55）；RMSNorm 旧维 ×0.7071；`wq` ×1.1547；`rope_base=10000^(64/48)=215443.469`。
- **初始化审计**：`data/supermodel_80m/growth_audit.json`，`verdict=pass`；NLL 差 `-0.001149`、top-1 一致率 `0.9916`。
- **后续多级生长条件**：只有 80M 自身 checkpoint 在 A/B 课程上证明有效，且多级结构生长相对单次扩展有可复现实测收益时，才增加 40M 中间档；否则保持一次扩展。

## 3. 数据课程 v2 与数据规模风险

### 3.1 当前数据实测（`data/supermodel_80m/data_audit.json`）

| 指标 | 实测值 |
|---|---|
| 总样本 / train / val | 4,350 / 4,133 / 217 |
| 总 token | 487,448 |
| 平均长度 / max_len | 112.06 / 320 |
| 长度分桶（≤64 / 65–160 / 161–320 / >320） | 1,563 / 1,499 / 1,288 / 0 |
| 精确 train/val 泄露 | 0 |
| 5-gram 近重复（val 覆盖率 ≥0.8） | **155/217 = 71.43%** |
| val 5-gram 覆盖均值 / p95 | 0.8043 / 0.9839 |
| 80M tokens/param | **0.006207** |
| 达到 1× / 20× 参数所需 token | 78.5M / 1.57B |

**判断**：当前数据只适合做“能否跑通、能否过拟合、生长初始化是否对齐”的冒烟/排错；不能作为 80M 通用能力验收依据。验证集与训练集模板高度重叠，现有 val_loss 会偏乐观。

### 3.2 课程 v2（`data/supermodel_80m/curriculum_80m.json`）

- **阶段 A（A_foundation，600 步，max_seq=512）**：chat_short 24 / math_direct 24 / chat_long 6 / math_long 6 / paper 4；WSD：warmup 90 + stable 300 + decay 210；peak lr 2e-4。
- **阶段 B（B_hard_long，600 步，max_seq=1024）**：chat_short 8 / math_direct 8 / chat_long 24 / math_long 16 / paper 12；WSD：warmup 60 + stable 240 + decay 300；peak lr 1e-4。
- **回放**：每阶段 replay_ratio 0.5，只从旧训练集固定抽样，不读验证集/探针。
- **长度分桶**：阶段 A 按长度分桶减少 padding；阶段 B 前必须把 `data.npz`（当前 max_seq=320）按 tokenizer 重新打包为 1024，不能直接把 320 序列当 1024 用。
- **数据扩充目标**：先到 20M–50M tokens 做 80M 首轮有效训练与评测，再向 100M–200M+ tokens 推进；上线门禁最低要求 1× 参数（78.5M tokens），推荐按 20×（1.57B tokens）长期规划。
- **去重与重切分**：先清理 5-gram 近重复，再按去重后语料重新切 train/val；目标 val 近重复率 `<=30%`、精确泄露 0。

## 4. 训练稳定性与质量保障

- **精度**：T4 使用 FP16 autocast + GradScaler；仅 Ampere+ 使用 BF16；LM head 前 `logits.float()` 保持 FP32 交叉熵。
- **优化**：AdamW，weight_decay 0.02，label_smoothing 0.02，z-loss 1e-3，grad_clip 1.0；WSD 调度按课程 v2。
- **监控**：每 10 步记 loss/lr/grad_norm；每 100 步跑验证与生成探针；每 200 步存 optimizer/scheduler/scaler/RNG；同时保留 `last` 与 `best`。
- **异常处理**：NaN/Inf 立即熔断；连续 3 步 loss > 1.5×EMA 触发回退最近 good checkpoint 并降 LR；同一 run 回退上限 3 次；外层脚本最多自动重启 3 次。
- **评测证据**：
  - 生成探针至少 12 条，`clean>=90%`、`pass>=80%`，并报告 Wilson 95% 置信下界（门禁要求 clean lower>=0.60、pass lower>=0.50）；
  - 旧任务保持率 `>=0.75`；
  - 多顺序持续学习报告 `status=ok`、`n_orders>=2`、`order_sensitive=false`；
  - 零输出层参数占比 `<=2%`（防止插入层 wo/w2 未训练仍为零）；
  - `trained=true`、`steps>=1200`。

## 5. 门禁与产物

- **生长审计**：`python scripts/80m_growth_audit.py --out data/supermodel_80m/growth_audit.json`，当前 `pass`。
- **数据审计**：`python scripts/audit_80m_data.py --out data/supermodel_80m/data_audit.json --json`，当前正确暴露近重复与数据量不足。
- **80M 门禁**：`python scripts/80m_gate.py --model <path> --stage 80m --json`；当前候选 `FAIL`，原因包括 `trained=false/steps=0`、零输出层 16.5%、数据近重复 71.4%、tokens/param 0.0062、缺少探针/保持率/多顺序报告。
- **10M 回归门禁**：`python scripts/80m_gate.py --model data/supermodel/model.npz --stage 10m --json`，当前 `PASS`。
- **单测**：`pytest tests/test_80m_growth.py -q`，覆盖形状、近函数保持与参数公式。

## 6. 尚未完成 / 下一步

1. 扩充并去重语料，重建 val；至少先达到 78.5M tokens（1×）并通过数据门禁。
2. 编写并上 Kaggle/Colab T4 实跑 80M 训练脚本（当前已有 T233 方案和 10M PyTorch 训练器，但 80M 训练脚本尚未落地实跑）。
3. 训练后补齐 `eval_chat_normalize`（≥12 探针）、`old_task_retention`、`continual_order_report` 并回填 meta。
4. 所有 T4 显存峰值、吞吐、时长、loss 数值必须实跑后回填；在此之前保持“待验证”，不得宣称 80M 已训练或已上线。