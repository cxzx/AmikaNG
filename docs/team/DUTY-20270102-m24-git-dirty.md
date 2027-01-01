# 问渠岗位巡检｜git_dirty｜DUTY-20270102-m24

## 岗位使命
让冻结评测集可信、标注口径一致、指标透明，并确保自动分数经过人工抽样复核、坏样本可分类、差异可解释。

## 检查范围
- 岗位：问渠（评测与数据标注负责人）
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能：`m24`
- 本轮轮岗重点：自动指标与人工抽检
- 本轮探针：`git_dirty`
- 探针参数：无
- 棋查仓：`D:\AmikaNG`、`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`

## 结论
**本轮未取得真实 `git_dirty` 探针输出。**因此六个仓库的清洁度均为未验证；不能判定 PASS/FAIL，也不能把历史巡检报告或推断当作本轮证据。

本轮口径：
- 自动分：未验证，待真实探针产出
- 人工抽检比例：0/6 仓库可执行核验，0%
- 坏样本统计：未验证；坏样本数未知，不能记为 0
- 差异解释：无可比数据，暂不解释

## 岗位技能依据
岗位技能卡对本轮的要求是：
- 自动分必须配人工抽样复核；
- 记录坏样本比例与典型失败；
- 不把自动指标当全部；
- 报告包含自动分、人工抽检比例、坏样本统计，并解释差异。

对应任务资料证据位于本任务附件的 L1 第 10-16 行及岗位技能摘录第 768-770 行。

## 真实证据
### 1. 探针执行
本轮尝试运行本机命令时得到真实权限错误：

```text
Permission denied because no interactive user response was available.
Retry in an interactive session so the user can approve it, or try an alternative
that does not require this permission.
