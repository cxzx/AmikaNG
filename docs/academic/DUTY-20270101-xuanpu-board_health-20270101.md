# 玄圃岗位探针巡检｜board_health｜2027-01-01（r2）

## 岗位使命
算法研究负责人：把模型结构、微调、蒸馏、并行取舍算明白，用对照实验说话。
本轮轮岗重点技能：**蒸馏与软标签**（来源 S15「81-蒸馏篇」，见 `team/role_skills.py` SOURCES 表第 15 条，L26 附近）——教师软标签 + 温度调节把知识蒸给学生；同一冻结集对比，记录温度与权重。
验收标准（L1 原文口径）：蒸馏前后同集指标可对比；温度是显式可调参数；无提升就如实记录。

## 指令冲突声明
L1 要求「必须执行 board_health 探针并贴真实输出」，但本轮被限定为纯模型推理（禁止工具标签、一次交付）。按团队事实库既定口径：探针命令原文照贴、输出标「未验证·待执行」，不编造输出，不引用历史 DUTY/standup 记录充当本轮证据。

## 检查范围
- 探针：board_health（参数：无），覆盖五个拆分仓（AmikaCore / AmikaQinglong / AmikaTeam / AmikaAssistant / AmikaDSH）与主库 D:\AmikaNG 的看板健康状态。
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`（调度器已注入前 11000 字只读快照，玄圃段落在快照未覆盖部分，标「待核实」）。
- 蒸馏相关代码/实验：应位于青龙模型仓 `D:\AmikaRepos\AmikaQinglong`（qinglong_model/、experiments/）或主库 experiments/，本轮未实际读取（见证据 E2）。

## 证据
| 编号 | 证据 | 状态 |
|---|---|---|
| E1 | 探针命令原文（照贴，见下） | 未验证·待执行 |
| E2 | 岗位技能卡命令 `python role_skills.py show xuanpu`（在 team 目录运行） | 未验证·待执行 |
| E3 | 蒸馏实现检索 `git grep -n -i "distill\|temperature\|soft_label" -- D:/AmikaRepos/AmikaQinglong` | 未验证·待执行 |
| E4 | `team/role_skills.py` SOURCES 表含 `"S15": "81-蒸馏篇"` | 已实测（L2 只读快照原文，可定位） |

### E1 探针命令原文（board_health）
