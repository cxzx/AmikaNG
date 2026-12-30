# T231 青龙 80M｜生长架构与权重映射说明

实现：`amika_ng/selfmodel/growth_80m.py`；构建脚本：`scripts/build_80m_candidate.py`；生长审计：`scripts/80m_growth_audit.py`；单测：`tests/test_80m_growth.py`；报告：`data/supermodel_80m/growth_map_10m_to_80m.json`、`data/supermodel_80m/growth_audit.json`；候选权重：`data/supermodel_80m/candidate_init/model.npz`。

## 目标档与实测参数
- 10M v3：10,067,328 参数，d_model=384/6层/8头/4 KV头/d_ff=1024/max_seq=320/head_dim=48/rope_base=10000。
- 80M 档：精确 **78,536,448** 参数（78.54M，非整 80M），d_model=768/12层/12头/6 KV头/d_ff=2048/max_seq=1024/head_dim=64；已由脚本对候选 npz 全部数组求和核对。
- 80M 候选的有效 RoPE base 为 **215443.46900318822**（由 10000^(64/48) 推导，用于保持旧 head 维频率）。

## 生长顺序与映射规则
1. **一次结构扩展**：6→12 层，采用中层插入 `layer_map=[0,1,2,3,3,3,3,3,3,3,4,5]`；首次出现的旧层完整复制，插入的重复层 `wo/w2` 置零，初始为恒等残差。新增层为 4–9，共 6 层；新增层零输出参数 12,976,128，占 16.52%。
2. **宽度与头维扩展**：384→768、d_ff 1024→2048；`wq/wk/wv/wo` 按 RoPE 前半/后半配对方式补零：旧 head 的 0–23 维映射到新 head 的 0–23 维，旧 head 的 24–47 维映射到新 head 的 32–55 维，其余新增维度置零；`wk/wv` 从 4 个 KV 头补到 6 个。
3. **近函数保持补偿**：
   - RMSNorm 旧维权重乘 `sqrt(384/768)=0.70710678`，抵消宽度补零后 mean-square 减半带来的放大；
   - `wq` 旧维乘 `sqrt(64/48)=1.15470054`，抵消 head_dim 变大后 `1/sqrt(dh)` 注意力缩放变化；
   - `rope_base` 调为 `10000^(64/48)`，使旧 48 维在位置编码中的旋转频率保持不变；
   - `wte` 右侧补零；`ln1/ln2/ln_f` 新维度填 1。
4. 不覆盖 `data/supermodel/model.npz`；候选元信息写 `candidate=true, trained=false`。

## 实测结果（2026-12-30）
- 构建输出：参数量 78,536,448；候选文件 62,517,212 字节；退出码 0。
- `scripts/80m_growth_audit.py`：`verdict=pass`，结构谱系 `lineage_ok=true`，零输出插入层与新增维度补零检查通过，有效 rope_base 一致。
- 功能保持校准（验证集 16 条、最多 320 token、共 1,190 个有效 target token）：
  - 10M NLL = 1.952642；80M 候选 NLL = 1.951493；
  - NLL 差 `-0.001149`（阈值 `<=0.01`）；top-1 一致率 `0.9916`（阈值 `>=0.98`）。
- `pytest tests/test_80m_growth.py -q`：覆盖小配置 shape/前向、近函数保持（head_dim 变化）与 80M 参数量公式。

## 严格等价性声明
该映射是**近函数保持初始化**，不是逐位严格等价：eps、float32 舍入以及后续训练都会带来差异。上述校准只证明“生长初始化没有破坏 10M 已有函数”，**不证明 80M 已训练或已具备上线质量**；候选必须完成 T233 训练与 T234 质量门禁后才能替换线上。当前候选不得上线。

## 口径冲突修正
- 旧版 T233 文档写的 `d_ff=3072` 与候选/门禁不符，已统一为 `d_ff=2048`。
- 旧版 T231 plan 中的“隔离段接回/embedding 复制加噪”是远期候选构想；当前 `growth_80m.py` 实现的是零输出层插入 + 宽度补零 + 近函数保持补偿，不宣称已实现隔离段。
- T4（Turing）不支持 BF16 硬件加速，训练方案统一为 FP16 autocast + GradScaler；BF16 仅在 Ampere+ 可用。