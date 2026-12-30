# T231 青龙 80M｜生长架构与权重映射说明

实现：`amika_ng/selfmodel/growth_80m.py`；构建脚本：`scripts/build_80m_candidate.py`；单测：`tests/test_80m_growth.py`；报告：`data/supermodel_80m/growth_map_10m_to_80m.json`；候选权重：`data/supermodel_80m/candidate_init/model.npz`。

## 目标档与实测参数
- 10M v3：10,067,328 参数，d_model=384/6层/8头/4 KV头/d_ff=1024/max_seq=320/head_dim=48。
- 80M 档：精确 **78,536,448** 参数（78.54M，非整 80M），d_model=768/12层/12头/6 KV头/d_ff=2048/max_seq=1024/head_dim=64；已由脚本对候选 npz 全部数组求和核对。

## 生长顺序与映射规则
1. 深度先做：6→12 层，采用中层插入 `layer_map=[0,1,2,3,3,3,3,3,3,3,4,5]`；首次出现的旧层完整复制，插入的重复层 `wo/w2` 置零，初始为恒等残差。
2. 宽度后做：384→768、d_ff 1024→2048；`wq/wo` 按头把 48 维补零到 64 维再扩展，`wk/wv` 从 4 个 KV 头补到 6 个，新增维度全零；norm 新维度填 1，缺失输出维零填充。
3. 合并词嵌入 `wte`：860×384→860×768，右侧补零。
4. 不覆盖 `data/supermodel/model.npz`；候选元信息写 `candidate=true, trained=false`。

## 实测结果
- `scripts/build_80m_candidate.py` 实测输出：参数量 78,536,448；候选文件 62,376,154 字节；退出码 0。
- 候选可用 `SelfLM.load()` 加载，输入 (1,8) token 前向输出 (1,8,860)，全部有限，最大绝对值约 10.51。
- `pytest tests/test_80m_growth.py -q`：2 passed（小配置 shape/前向 + 80M 参数量公式）。

## 严格等价性声明
初始映射**不是严格函数等价**：head_dim 48→64 会改变注意力缩放（1/√dh）与 RoPE 频率，新增层虽为零输出，旧层输出也只在补零近似意义下接近 10M。必须经过训练校准和 T234 质量门禁后才能作为 80M 候选验收；当前候选不得上线。
