# T252 龙女检查清单对照实验

## 产品假设

对龙女助手，若在任务执行前强制展示并要求完成一份最小交付检查清单，任务完成率应至少提升 5 个百分点，并在双臂样本量各 300、alpha=0.05 下通过统计检验。

## 实验设计

| 项目 | 口径 |
|---|---|
| 自变量 | A：基线提示；B：基线提示加最小交付检查清单 |
| 固定种子 | 20261230 |
| 样本量 | 每臂 300；总计 600 |
| 主指标 | task_completed（二分类任务完成率） |
| 次指标 | quality_7pt（7 分制任务质量） |
| 统计方法 | 双侧双比例 z 检验 |
| 通过门槛 | 完成率差值 > 5 个百分点且 p < 0.05 |

这是受控合成数据实验，用于验证脚本口径、种子可复现性和决策门槛，不代表真实龙女用户表现。

## 执行

```text
python experiments/t252_longnv_ab_experiment.py --seed 20261230 --arm-size 300 --base-rate 0.62 --checklist-effect 0.08 --alpha 0.05 --output-dir team/experiments/t252
python -m unittest tests/test_t252_longnv_ab_experiment.py
