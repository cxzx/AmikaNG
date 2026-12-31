# 80M 自研 LIF 模型第二轮文献打磨（2026-12-31）

## 结论先行

本轮把文献中可落地的稳定性/监督改进写进了自研 80M LIF 训练链路，并修复了一个会严重低估验证集覆盖面的评估缺陷：

- 模型/训练新增：`mp_init`（MP-Init 末步膜电位均值 EMA 初始化）、`atan` / `boxcar` / `trsg` 替代梯度（默认仍 `sigmoid`，旧检查点不变）、LIF 初始 `decay/threshold` 确定性分散、`forward_aux` 中间层深监督（AuxCE）、按 LIF 角色的发放率/零值/饱和统计与注意力零行比例、训练步关闭逐 LIF 统计同步。
- 训练脚本新增：`--lr-schedule wsd`、`--surrogate`、`--mp-init`、`--neuron-init-spread`、`--aux-ce-weight/decay`、`--avoid-empty-windows`，以及 `tokens_seen / supervised_tokens_seen` 实际监督 token 计数。
- 评估修复：旧 `evaluate()` 对每个验证 pair 只取前 `seq=256` 个 token，224 个验证 pair 实际只评到 **9,074 / 118,773** 个目标 token（7.64%）；长回答后半段完全没被评估。新实现按 `seq` 分块覆盖整条序列，并按目标 token 汇总 loss/acc/top5/bits-per-token/perplexity。
- 旧检查点仍可加载：`best_lif_80m.npz`（step9500）在本轮代码下 CPU 加载成功，78,536,592 参数、72 个 LIF，前向有限；未训练验证不改变权重。
- **本轮已在本机 CPU 上对 step9500 做了全量 118,773 token 复测**：`val_loss=4.727013`、`val_token_acc=0.084843`、`val_top5_acc=0.234329`、`val_bits_per_token=6.819638`、`val_perplexity=112.9576`（617 个窗口、224 pairs）。此前报告的 `val_token_acc=0.121887 / val_loss=4.420639` 只是在旧评估器覆盖的 9,074 token 偏置子集上的数值，不能当作全量验证结论；真实全量基线更低，差距更清楚。
- **门禁仍未通过**（全量 token acc 8.48% 远低于 0.80），不能替换线上 10M v3，也不宣称 80M 达标。完整复测 JSON 在 OneDrive `reports_20261231/v100_fp32_long/eval_full_coverage_cpu_best9500.json`。

## 1. 数据与评估口径诊断

对 `training_data_v4/data.npz`（100,055 pairs，82,000,555 tokens，vocab 860）做了本地统计：

| 项目 | 数值 |
|---|---:|
| train / val pairs | 99,831 / 224 |
| 全量目标 token（`tg != -100`） | 62,733,382（train）/ 118,773（val） |
| val 每 pair 目标 token 中位数 | 776.5 |
| val 目标区起点中位数 | 226.0（90 分位 822.4） |
| 旧 `evaluate` 实际覆盖 val 目标 token | 9,074（7.64%；224 个 pair 中只有 154 个 pair 在前 256 token 内有目标） |
| 新 `evaluate` 全序列覆盖 val 目标 token | 118,773（100%，617 个非空窗口） |
| val 目标平均 bytes/token | 1.5895（train 1.7177；由 tokenizer 合并表字节长度计算） |
| 验证集 unigram 基线 | 5.76% |
| 验证集 bigram 回退基线 | 6.72% |
| 旧口径 / 新全量 step9500 val_loss | 4.420639（9,074 token）/ **4.727013**（118,773 token） |
| 旧口径 / 新全量 step9500 val_token_acc | 12.19%（9,074 token）/ **8.48%**（118,773 token） |
| 新全量 step9500 val_top5_acc | 23.43% |
| 新全量 step9500 val_bits_per_token / perplexity | **6.8196 bits/token**（约 4.29 bits/byte）/ **112.96** |
| 数据源分布（train / val） | train 81,103 条 source=6；val 仅 source=1/2/3（198/25/1） |

两点必须如实记录：

1. **旧验证指标偏置**：旧实现固定 `s=0`，验证样本里大量 prompt 超过 256 token，目标回答从 256 之后开始，因此旧 `val_tokens=9,074` 只覆盖前面一小段；修复后训练脚本内快速验证会覆盖被选中 pair 的全部目标 token，完整验证需显式传 `--eval-batches 0`（或足够大的值）以覆盖 224 个 pair。
2. **0.80 token 准确率阈值不现实**：语料是自然文本续写（中文小说/资讯/代码/对话混合），不是封闭分类任务；unigram 5.76%、bigram 6.72%，而 80M 模型旧口径 12.19% 已高于 n-gram，但距离 0.80 仍很远。小型语言模型文献通常用 bits/byte 或 perplexity 比较（如 NeuraTensor 报告 Tiny Shakespeare bits/byte 2.650→2.393；SymbolicLight 报告高 encoder 稀疏度与 bits/byte），**0.80 精确 token 准确率不是合理的语言模型门禁**。本轮不擅自修改默认 `--gate-acc 0.80`（保持 `gate_pass=false` 的诚实状态），建议下一轮评审把主门禁改为：bits/token（或 bits/byte）+ 固定提示续写/生成评测 + 线上回归安全门禁，0.80 作为历史遗留字段保留并另设合理解释。

## 2. 本轮文献与落地映射（仅借思想、来源登记，clean-room 自研）

| 来源 | 关键思想 | 本轮落地 |
|---|---|---|
| MP-Init / TrSG，https://arxiv.org/abs/2511.08708v1 | 用末时间步膜电位均值 running mean 作为下一批 `U[0]`，缓解 temporal covariate shift；TrSG 用相对尺度代理梯度稳定阈值梯度 | `LIFSpikeRate` 新增 `mp_init` + `mp_mean` buffer（训练时按 `mp_momentum` 更新，eval 冻结并用 buffer 初始化）；保留 `trsg` |
| NeuraTensor，https://arxiv.org/abs/2612.36984 | 窄 surrogate gradient 与所有神经元相同初始 decay 是质量差距；更宽 surrogate + decay 分散可改善 bits/byte | 新增 `AtanSurrogateSpike`（相对尺度 ATan，`kappa` 可调）与 `BoxcarSurrogateSpike`（相对阈值窗口宽度）；`neuron_init_spread` 确定性分散每个 LIF 的初始 decay/threshold |
| NeuronSpark，https://arxiv.org/pdf/2603.16148 | PLIF 结构化初始化：decay 在多时间尺度分散、阈值按目标发放率校准；leakage-current 传层；脉冲饱和/静默问题 | 本轮落 `neuron_init_spread` 与按角色 spike 统计（zero/one frac、attention 零行比例），为下一轮阈值校准提供可观测指标 |
| 闭式稳定 SNN 初始化，https://arxiv.org/pdf/2612.07709 | 目标发放率 0.5 的闭式权重/偏置初始化，避免 dead/saturated 神经元 | 登记为下一轮候选（需要按层权重方差重参数化，未在本轮改动旧权重结构） |
| SymbolicLight，https://arxiv.org/html/2605.21333v3 | ATan surrogate `1/(1+(κa)^2)`、共享 decoder、AuxCE 深监督（λ=0.3、ρ=0.5 指数降权）；encoder 零脉冲比例高不等于全模型稀疏 | 新增 `forward_aux()` 返回中间层 logits；训练脚本支持 `--aux-ce-weight`/`--aux-ce-decay`；用角色统计避免只看总平均发放率 |
| SmolLM2，https://arxiv.org/pdf/2502.02737v1.pdf；MobileLLM-R1/R2，https://arxiv.org/html/2509.24945v1/、https://arxiv.org/pdf/2611.39870 | 小模型数据质量/去重/分类过滤/多阶段课程与数据混合 | 本轮保留为下一轮数据治理方向；当前 v4 语料先修评估与训练稳定性，不盲扩劣质数据 |
| 非英语高质量数据重复，https://arxiv.org/html/2604.28075v2 | 非英语语料中高质量数据多 epoch 重复可优于单遍更大低质量数据 | 支持 6h 内对 v4 语料多轮采样（当前训练仅消耗约 9.7M 总位置，占比很小） |
| Alfa 1，https://arxiv.org/pdf/2612.14880 | 小模型可有意过训练（519.7M 用 80B tokens≈154 tokens/param）；warmup-stable-decay 与退火阶段提质 | 训练脚本新增 `wsd` 学习率调度（`--wsd-decay-frac`）与恢复稳定阶段；报告真实监督 token 数 |
| 有限数据递归 Transformer，https://arxiv.org/html/2608.26973 | 固定数据预算下参数规模存在最优点，标准小 Transformer embedding 占比大 | 登记为架构候选；当前 80M 的 embedding 仅 860×384≈0.66M，不优先改结构 |
| Compute Optimal Tokenization，https://arxiv.org/html/2605.01188v2 | 按 bytes/param 而非 tokens/param 衡量；小词表/低压缩率在部分设置不劣于大 BPE | 当前 vocab=860 很小、压缩率低，不盲目扩词表；下一轮先测 bytes/token 与 bits/byte 再决定 |
| 中文 SubChar/词表扩展，https://arxiv.org/html/2106.00400v3、https://arxiv.org/html/2304.08177、https://arxiv.org/pdf/2510.12285 | 中文亚字符/词表大小影响编码效率 | 登记为数据/分词候选，待统计 v4 的 bytes/token 与 OOV 后再定 |

边界：以上只登记方法与链接，未复制任何第三方源码、权重、数据或外部脉冲库；新增算子/初始化/损失全部在自研 `experiments/spiking_transformer.py` 内实现。

## 3. 代码改动清单

- `experiments/spiking_transformer.py`（新增 tracked）
  - `AtanSurrogateSpike`、`BoxcarSurrogateSpike`；`LIFSpikeRate` 支持 `surrogate=sigmoid|trsg|atan|boxcar`、`surrogate_kappa`、`surrogate_width`、`mp_init`、`mp_momentum`；非 learnable 的浮点阈值路径修复 `.detach()` 兼容。
  - `LIFSpikeRate` 记录 `last_rate/last_zero_frac/last_one_frac`；`record_stats` 可关闭，训练脚本在训练步关闭以避免 72 个 LIF 的逐元素 GPU 同步。
  - `SpikingBlock` 透传新参数；coact 注意力记录 `last_attn_row_zero_frac`。
  - `SpikingLM` 新增 `surrogate`、`surrogate_kappa`、`surrogate_width`、`mp_init`、`mp_momentum`、`neuron_init_spread`、`neuron_init_seed` 配置；`_apply_neuron_init_spread()` 确定性分散 72 个 LIF 的初始 decay/threshold；`forward_aux()` 提供 L-1 个中间层 logits；`set_stat_recording()`；`spike_stats()` 增加 `by_role` 与 `attn_zero_row_frac`。
  - `export_npz` / `from_npz` / `load_numpy_params` 保存读取 `mp_mean` 与新配置；旧 npz 无这些键时默认 `sigmoid`、`mp_init=False`、`spread=0`。
- `experiments/continuous_ref.py`（新增 tracked，供 KD 教师导入，不参与线上推理）
- `scripts/train_spiking_80m_colab.py`（新增 tracked）
  - `evaluate()` 改为全序列分块覆盖；返回 `val_top5_acc`、`val_bits_per_token`、`val_perplexity`、`val_pairs`、`val_windows`。
  - `make_batch(avoid_empty=True)` 对落在无监督前缀的随机窗改为围绕随机目标位置取窗。
  - 新增 `lr_at(..., schedule="cosine|constant|wsd")`；新增 `--surrogate`、`--surrogate-kappa`、`--surrogate-width`、`--mp-init`、`--mp-momentum`、`--neuron-init-spread`、`--neuron-init-seed`、`--aux-ce-weight`、`--aux-ce-decay`、`--avoid-empty-windows`；
  - 训练日志/进度/报告累计 `tokens_seen`（总位置）与 `supervised_tokens_seen`（实际算 loss 的目标 token）。
  - 训练步关闭 LIF 统计；评估时临时开启并恢复。
- `tests/test_lif80m_literature_round2.py`：14 项测试，覆盖 4 种替代梯度、MP-Init（训练更新/eval 不更新/改变输出）、初始化分散有界且不塌缩为同一值、AuxCE 梯度可达首层、角色统计、npz 新旧兼容、全序列评估 token 数、WSD/cosine、空窗规避、训练脚本 CPU 全特性冒烟（2 步，输出报告/权重）。

## 4. 验证结果

- 新测试：`pytest tests/test_lif80m_literature_round2.py -q` → **14 passed**（CPU，约 23s）。
- 既有相关回归：`test_selfmodel_spiking_training_audit.py`、`test_neuron_level.py`、`test_neuron_level_v4_gate.py`、`test_selfmodel_biosignal_readout.py`、`test_selfmodel_paired_evaluation.py`、`test_selfmodel_inner_critic_audit.py` → **48 passed**。
- 真实 80M checkpoint 兼容：`best_lif_80m.npz` step9500 加载 2.79s，参数 78,536,592、LIF 72；CPU 前向 `(1,32,860)` 有限；角色发放率 `qkv 0.4118 / q 0.4850 / k 0.4887 / v 0.3982 / attn 0.2007 / ff 0.5116`（旧权重无 mp_mean，buffer 全 0）。
- 全量验证（118,773 目标 token，seq=256、batch=4、CPU，耗时 584.1s）已落到 `v100_fp32_long/eval_full_coverage_cpu_best9500.json`：
  - `val_loss=4.727013`、`val_token_acc=0.084843`、`val_top5_acc=0.234329`、`val_bits_per_token=6.819638`、`val_perplexity=112.9576`、`val_tokens=118773`、`val_windows=617`；
  - 全量角色统计：`qkv mean 0.4295/zero 0.5367/one 0.3984`、`q 0.4718/0.4974/0.4442`、`k 0.4840/0.4840/0.4543`、`v 0.4155/0.5404/0.3749`、`attn 0.2408/0.6151/0.1315`、`ff 0.4961/0.4899/0.4829`，`attn_zero_row_frac=0.2595`；说明 q/k/v/qkv/ff 仍有大量神经元在 0 与 1 两端饱和，attention 有 25.95% 的查询行完全无脉冲（被 `clamp_min(1.0)` 退化为零权重），是下一轮重点。
  - 与 n-gram 基线相比：模型 8.48% 高于 unigram 5.76% / bigram 6.72%，但提升有限；按 1.5895 bytes/token 折算约 4.29 bits/byte，仍明显不足。

## 5. 1 月 1 日新免费 6 小时 GPU 的落地计划

> 今天（12/31）免费 6h 时长已在 00:00 到期，V100 实例 17:46 已释放；本机只有 CPU，因此本轮只做 CPU 可验证的代码/测试/文档与真实权重诊断。1 月 1 日领取新 6h 后按下列顺序执行，先短诊断再长训，任何一步不稳定就回退。

### Step A：先用修复后的评估复测基线（约 1–3 分钟 GPU）

```bash
python scripts/train_spiking_80m_colab.py \
  --weights /content/dl/best_lif_80m.npz \
  --resume /content/dl/best_lif_80m.npz --start-step 9500 --steps 9500 \
  --data /content/dl/data.npz --out-dir /content/lif_out_r2_eval \
  --eval-seq 256 --eval-batch 1 --eval-batches 0 \
  --residual-centering 1 --attn-threshold 12.0 --trsg 0 \
  --surrogate sigmoid --mp-init 0 --neuron-init-spread 0.0 \
  --amp 0 --load-optimizer 0
```

记录 `val_tokens=118773`、`val_loss`、`val_token_acc`、`val_top5_acc`、`val_bits_per_token`、`val_perplexity` 与 `by_role` 发放率；这是后续所有对照的公平基线。

### Step B：新配方 200–500 步短消融（约 5–15 分钟）

```bash
python scripts/train_spiking_80m_colab.py \
  --weights /content/dl/best_lif_80m.npz \
  --resume /content/dl/best_lif_80m.npz --start-step 9500 --steps 10000 \
  --data /content/dl/data.npz --out-dir /content/lif_out_r2_pilot \
  --drive-dir /content/drive/MyDrive/amika/supermodel_80m_lif_r2 \
  --batch 8 --seq 256 --eval-seq 256 --eval-batch 1 --eval-batches 0 \
  --eval-every 100 --save-every 100 --log-every 25 \
  --lr 1e-5 --min-lr 1e-6 --warmup 100 \
  --lr-schedule wsd --wsd-decay-frac 0.2 \
  --surrogate atan --surrogate-kappa 1.0 \
  --mp-init 1 --mp-momentum 0.9 --neuron-init-spread 0.25 \
  --aux-ce-weight 0.3 --aux-ce-decay 0.5 \
  --freeze-neuron-params 0 \
  --residual-centering 1 --nat-comp 1 \
  --param-clip-norm 1.0 --grad-clip 1.0 --grad-skip-norm 100.0 --skip-loss 7.0 \
  --amp 0 --load-optimizer 0
```

观察：`grad_norm` 是否被 `grad_skip_norm` 大量跳过、`gN` 是否有限不爆、`val_loss`/`val_bits_per_token` 是否下降、`by_role` 的 `zero_frac/one_frac` 是否从双峰饱和回落、`attn_zero_row_frac` 是否过高。若 `freeze-neuron-params 0` 导致不稳定，保持其它新特性并回退 `--freeze-neuron-params 1`；若 ATan 不合适，再试 `--surrogate trsg`（注意历史 attention threshold=12 下 TrSG 梯度放大问题，本轮已用相对尺度与均值阈值梯度，但仍需短测）。

### Step C：稳定则用剩余时长续训（batch 8–16、seq 256，6h 内）

保持同一 `--out-dir`、`--resume` 最新 `latest_lif_80m.npz` + `train_state.pt`、`--load-optimizer 1`，`--steps` 设为本轮计划总步数（如 40000–60000，视短测速度），`--lr-schedule wsd`；务必保留 `--eval-batches 0` 做最终全量 118,773 token 评估并回传 `best/latest/train_state/training_report/eval_full_coverage`。任何门禁结论按全量验证与 `gate_pass` 诚实输出，不得用旧 9,074 token 口径或空壳/中间检查点替换线上模型。

## 6. 下一轮候选（本轮未做，避免一次引入过多变量）

1. 按角色目标发放率做阈值校准（NeuronSpark/CFS 闭式初始化），减少 `one_frac` 0.36–0.49 的饱和神经元；
2. 若数据 token 量成为瓶颈，对 v4 语料做领域/质量分层与多 epoch 课程（SmolLM2/Alfa 1/高质量重复文献），并补可商用公开数据集（智星云 FTP 需在实例内网尝试；HuggingFace 数据先过许可证）；
3. 长上下文训练：当前 `seq=256` 只覆盖片段，若 V100 显存允许，短测 `seq=512`/整段 1024 的收益；
4. 将 bits/token、bits/byte、固定 prompt 续写样例纳入门禁报告，替代不合理的 0.80 exact-token 单一阈值。
