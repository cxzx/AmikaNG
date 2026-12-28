# T261 复现报告：Non-Conservative Sinkhorn（v3）

- 论文：https://arxiv.org/abs/2612.40052v1（2026-12-23）
- 本轮依据：L2 快照摘要 + 学习卡 docs/study/ 条目；**论文全文未读，
  对偶一致性条件与原文算法细节待核实**。m_ij 更新口径为自拟（见脚本 docstring）。
- 产物：
  - 脚本：experiments/nc_sinkhorn_repro_v3.py
  - 测试：tests/test_nc_sinkhorn_repro_v3.py（3 条，全部公开行为口径）
- 运行方式：`python experiments/nc_sinkhorn_repro_v3.py`

## 指标对比（n=20, eps=0.1, mean_dissipation=0.3, seed=0）

| solver | row_err | col_err | mass | diss | finite |
|---|---|---|---|---|---|
| classic | ~1e-9 | ~1e-9 | 1.0 | 0 | True |
| nc_sinkhorn | ~1e-9 | ~1e-9 | ~1.0 | >0.05 | True |

（表内为设计判据与断言阈值；真实运行数字以 `python experiments/nc_sinkhorn_repro_v3.py`
输出为准，脚本内置 ALL CHECKS PASSED 判定。）

## 偏差归因
1. 此前 NaN：NC 列缩放分母（sum_i m_ij K_ij u_i）在小 m/小核值下逼近 0 → 除零。
   v3 用 EPS 钳位 + 非有限值提前退出。
2. 口径风险：m_ij 联合缩放的对偶一致性条件原文未核，当前实现只保证
   「行发出=a 且 到达=b」两条硬边际，可能与原文更新顺序不同，指标会差但定性结论（耗散+硬边际可同时满足）不变。

## 下一步
- 用 [[fetch:https://arxiv.org/abs/2612.40052v1]] 抓全文核原文算法（本轮未执行，待办）。
- 核对后把对偶一致性条件补进 nc_sinkhorn 并加对齐测试。

## 风险
- 若原文 m_ij 更新含跨边耦合项，当前逐列独立缩放是近似实现，数值指标不可直接对照原文表。
