# T231 青龙 80M｜生长架构与权重映射说明

实现：`amika_ng/selfmodel/growth_80m.py`；构建脚本：`scripts/build_80m_candidate.py`；生长审计：`scripts/80m_growth_audit.py`；单测：`tests/test_80m_growth.py`；报告：`data/supermodel_80m/growth_map_10m_to_80m.json`、`data/supermodel_80m/growth_audit.json`；候选权重：`data/supermodel_80m/candidate_init/model.npz`。

## 目标档与实测参数
- 10M v3：10,067,328 参数，d_model=384/6层/8头/4 KV头/d_ff=1024/max_seq=320/head_dim=48/rope_base=10000。
- 80M 档：精确 **78,536,448** 参数（78.54M，非整 80M），d_model=768/12层/12头/6 KV头/d_ff=2048/max_seq=1024/head_dim=64；已由脚本对候选 npz 全部数组求和核对。
- 80M 候选的有效 RoPE base 为 **215443.46900318822**（由 10000^(64/48) 推导，用于保持旧 head 维频率）。

## 生长顺序与映射规则（2026-12-30 修复版）
1. **一次结构扩展**：6→12 层，采用中层插入 `layer_map=[0,1,2,3,3,3,3,3,3,3,4,5]`；首次出现的旧层完整复制。插入层 4–9 的旧输出块 `wo/w2` 乘以 `INSERTED_OUTPUT_SCALE=0.005`，初始近似恒等但**非零**；新增行列用小随机非零值填充。
2. **宽度与头维扩展**：384→768、d_ff 1024→2048；`wq/wk/wv/wo` 按 RoPE 前半/后半配对映射旧 head（旧 0–23→新 0–23，旧 24–47→新 32–55），新增 head 维、新增输入/输出维、新增 head 和新增隐藏单元一律用 `NEW_CAPACITY_STD=0.0005` 的小幅非零随机值填充；`wk/wv` 从 4 个 KV 头扩展到 6 个。
3. **近函数保持补偿**：
   - RMSNorm 权重乘 `sqrt(384/768)=0.70710678`（含新增维，保证新增维可参与归一化）；
   - `wq` 乘 `sqrt(64/48)=1.15470054`，抵消 head_dim 变大后 `1/sqrt(dh)` 注意力缩放变化；
   - `rope_base` 调为 `10000^(64/48)`，使旧 48 维在位置编码中的旋转频率保持不变；
   - `wte` 新列、`w1/wg` 新行列、`w2` 新行列以小随机非零值填充，不再置零。
4. 不覆盖 `data/supermodel/model.npz`；候选元信息写 `candidate=true, trained=false`。

## 修复原因与实测结果（2026-12-30 v2）
- 旧版把插入层 `wo/w2` 与所有新增维度置零，导致新增宽度/头/MLP 单元梯度恒为零：600 步训练后 `resume_model.npz` 仍有 74.77% 参数精确为零，只唤醒了 12 个插入层输出张量。该方案已废弃并备份。
- 新版候选：**78,536,448 / 78,536,448 参数非零（100%）**，无整张量全零；候选文件 294,831,137 字节。
- `scripts/80m_growth_audit.py`：`verdict=pass`，`lineage_ok=true`，插入层与新增容量非零激活检查通过，有效 rope_base 一致。
- 功能保持校准（验证集 16 条、最多 320 token、共 1,190 个有效 target token）：
  - NLL 差 `-0.000395`（阈值 `<=0.01`）；top-1 一致率 `0.9874`（阈值 `>=0.98`）。
- 首步梯度实测（PyTorch，`torch_selflm.TorchLM.from_npz`）：78,536,448 个参数、110 个参数张量，`dead=0`（无零梯度张量），无 NaN/Inf。
- 门禁（`scripts/80m_gate.py`）已改为**逐元素**统计零值率，并默认读取 `data_audit_v3.json`；候选仍因未训练（`trained=false, steps=0`）和数据量不足被 80M 门禁正确拒绝。
- `pytest tests/test_80m_growth.py -q`：4 passed，覆盖 shape/前向、近函数保持、新增容量全非零及首步全参数梯度非零、80M 参数量公式。

## 严格等价性声明
该映射是**近函数保持 + 可训练扩展初始化**，不是逐位严格等价：eps、float32 舍入以及后续训练都会带来差异。上述校准只证明“生长初始化没有破坏 10M 已有函数且新增容量可训练”，**不证明 80M 已训练或已具备上线质量**；候选必须完成 T233 训练与 T234 质量门禁后才能替换线上。当前候选不得上线。

## 口径冲突修正
- 旧版 T233 文档写的 `d_ff=3072` 与候选/门禁不符，已统一为 `d_ff=2048`。
- 旧版“插入层 wo/w2 置零 + 宽度补零”方案已替换为小幅非零随机初始化；`growth_map_10m_to_80m.json` 中的 `new_capacity_init=small_random_nonzero` 为唯一口径。
- T4（Turing）不支持 BF16 硬件加速，训练方案统一为 FP16 autocast + GradScaler；BF16 仅在 Ampere+ 可用。
