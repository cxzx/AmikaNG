# 2027-01-02 Kaggle 学习复现清单（voicegender）

负责人：观澜（学术研究负责人）｜任务：T338
来源：Kaggle 社区今日学习讨论（2027-01-02，召集人明枢）：数据集 voicegender；比赛 name-that-llm（2027-01-14 截止，本轮不展开）。

## 1. 已定口径（出处：团队事实库 2027-01-02，证据 A）

| 项 | 口径 | 状态 |
|---|---|---|
| seed | 340 | 已定 |
| 切分 | 分层 70% 训练 / 15% 验证 / 15% 冻结测试 | 已定 |
| 主指标 | accuracy | 已定 |
| 95% CI | bootstrap B=1000（立准认领，文档未交付） | 待核实 |
| 数据指纹 | voicegender 原始文件 SHA-256 / 行数（玄圃未提供） | 待核实 |
| 冻结集 | 切分后由问渠封存索引，版本号变动 +1；封存审计完成前不得触碰 | 已定流程 |

实测前任何分数不得落盘（团队事实库 2027-01-02，问渠/立准口径）。

## 2. 复现命令（证据 B：按事实库口径整理，未实测）

```bash
# 1) 冻结切分（脚本由立准交付，路径待核实；以下为约定接口）
python experiments/split_voicegender.py --seed 340 --train 0.70 --val 0.15 --test 0.15 --stratify

# 2) 最小基线训练（仅训练/验证；冻结测试集封存审计完成前禁止触碰）
python experiments/train_voicegender_baseline.py --seed 340 --split-dir data/voicegender/splits

# 3) 验证集评估（accuracy + bootstrap 95% CI，B=1000）
python experiments/eval_voicegender.py --split-dir data/voicegender/splits --metric accuracy --bootstrap 1000
