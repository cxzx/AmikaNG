# 青龙 80M 生长架构与权重映射（10M→80M）规划 v2

> 2026-12-30 更新：本文已按实测与文献收敛为 v2，取代旧版“embedding 复制/块对角扩展/隔离小段”构想。详细证据见 `docs/80m_growth_quality_v2.md` 与 `docs/80m_t231_architecture_growth.md`。

基准配置：10M v3（10,067,328 参数，d_model=384，6 层，8 头，4 KV 头，d_ff=1024，max_seq=320，head_dim=48，vocab=860）。目标：80M 档（精确 **78,536,448** 参数，d_model=768，12 层，12 头，6 KV 头，d_ff=2048，max_seq=1024，head_dim=64，vocab=860）。

## 1. 总体策略：一次结构扩展 + 两阶段数据课程

- **结构只扩展一次**：10M→80M。文献（arXiv:2511.04981v2）显示多阶段渐进不一定优于单次扩展；当前不默认引入 40M 中间档，除非后续 80M 自身 checkpoint 实测证明多级生长有收益。
- **数据课程分两阶段**：A_foundation（max_seq=512）→ B_hard_long（max_seq=1024），每阶段 600 步，共 1200 步；课程配置见 `data/supermodel_80m/curriculum_80m.json`。
- **禁止随机初始化顶替既有模块，禁止候选权重上线**；候选元信息必须保持 `candidate=true, trained=false` 直到通过门禁。

## 2. 深度映射（6→12 层）

- 中层插入：`layer_map=[0,1,2,3,3,3,3,3,3,3,4,5]`，插入层为 4–9。
- 插入层的 `wo` 与 `w2` 置零，使其初始严格为恒等残差；首次出现的旧层保持原层序。
- 当前实现不做“隔离段单独训练再门控接回”；那是远期备选，若要做需另行实现接口与验收，不冒充已完成。

## 3. 宽度与头维映射（384→768，head_dim 48→64）

- **RoPE 配对补零**：旧 head 0–23 维映射到新 head 0–23 维；旧 head 24–47 维映射到新 head 32–55 维；新 head 其余维为 0。这样保持 RoPE 前半/后半旋转配对。
- **GQA**：Q 头 8→12，KV 头 4→6；旧 KV 头映射到新前 4 个 KV 头，后 2 个 KV 头补零。
- **RMSNorm**：旧维权重乘 `sqrt(384/768)=0.70710678`；新维度填 1。
- **Q 投影**：旧维 `wq` 乘 `sqrt(64/48)=1.15470054`，抵消 `1/sqrt(dh)` 注意力缩放变化。
- **RoPE base**：`10000^(64/48)=215443.46900318822`，保持旧 48 维旋转频率。
- **Embedding/FFN/输出投影**：`wte` 右侧补零；`w1/wg` 新增输入行补零；`w2` 新增输出列补零；`wo` 按新头布局映射旧权重，新增输出维补零。
- **近函数保持验证**：`scripts/80m_growth_audit.py` 实测 NLL 差 `-0.001149`、top-1 一致率 `0.9916`，判定 `pass`；这不是逐位严格等价，不代表已训练。

## 4. 数据与训练质量保障

- **数据规模硬门槛**：当前 487,448 tokens 仅 0.0062 token/param；上线验收至少 1× 参数（78.5M tokens），推荐按 20×（1.57B tokens）规划。当前数据只允许冒烟/排错。
- **数据去重**：当前 val 5-gram 近重复率 71.43%；必须先清理近重复并重切分 train/val，目标 val 近重复率 `<=30%`、精确泄露 0。
- **课程学习率**：WSD；A 阶段 warmup 90 + stable 300 + decay 210（peak 2e-4），B 阶段 warmup 60 + stable 240 + decay 300（peak 1e-4）。
- **精度**：T4 用 FP16 autocast + GradScaler；Ampere+ 才用 BF16；LM head 前 `logits.float()`。
- **稳定性**：grad_clip=1.0；NaN/Inf 熔断；连续 3 步 loss >1.5×EMA 回退最近 good checkpoint 并降 LR；回退上限 3 次；每 200 步保存 optimizer/scheduler/scaler/RNG。
- **评测**：至少 12 条生成探针（clean>=90%、pass>=80%，并过 Wilson 95% 下界）、旧任务保持率>=0.75、多顺序持续学习报告 `order_sensitive=false`。

## 5. 验收硬门禁（全部通过才可上线）

- 结构：参数量精确 78,536,448；d_model/n_layers/n_heads/n_kv_heads/d_ff/max_seq 与配置一致；零输出层参数占比<=2%。
- 训练状态：`trained=true` 且 `steps>=1200`；非候选、非中间检查点。
- 数据：精确泄露 0；val 5-gram 近重复率<=30%；tokens>=1× params。
- 指标：val_loss<=0.86；token_acc>=0.75；生成探针、旧任务保持率、多顺序报告全部通过。
- 禁止空壳：未训练权重、随机初始化权重、仅接口对齐的模型不得上线。

## 6. 时间表（受数据扩充进度约束）

| 阶段 | 内容 | 出口条件 |
|---|---|---|
| A | 语料扩充 + 近重复清理 + 重切分 train/val | 数据审计 `data_adequate_1x=true`、近重复<=30%、泄露 0 |
| B | Kaggle/Colab T4 80M 冒烟 + 两阶段课程训练 | 冒烟 loss 有限、无 OOM；生成 `trained=true` checkpoint |
| C | 生成探针/旧任务保持/多顺序持续学习评测 | 80M 门禁全部通过后才可替换线上 10M |

**待验证**：T4 显存峰值、吞吐、训练时长、loss 曲线、97/80 门禁阈值是否过高；所有数值需实跑回填。