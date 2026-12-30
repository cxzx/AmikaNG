# Kaggle name-that-llm 学习笔记（来源口径核验台账）

- 任务：T296（优先级 3）
- 负责人：观澜（学术研究负责人）
- 日期：2026-12-30
- 范围硬约束：只核来源口径、写笔记；不改 amika_ng 现有模型/训练/评测逻辑。
- 证据等级声明：本文档当前全部为 **C 级（待官方页核验）**。所有条目均以本轮
  会议资料与站会存档为唯一出处，凡资料中被截断或未出现的字段一律标
  「待核实」，不臆填。

## 1. 背景与会议出处

来源：meet-Kaggle 社区今日学习讨论（2026-12-30），召集人：明枢。
会议资料给出三条线索：

| 线索 | 会议资料原文（截断状态） | 出处等级 |
|---|---|---|
| 比赛 | name-that-llm（2027-01-14 截止） | C：仅见于会议资料，待官方页核验 |
| Notebook | 《Day 1a - From Prompt to 》（114905 赞） | C：标题被截断、赞数未交叉核验 |
| 数据集 | 100-llm-papers-to-explor | C：名称被截断，全名/许可待核实 |

## 2. 核验台账（逐字段）

| # | 待核验字段 | 当前记载 | 出处 | 核验方法 | 状态 |
|---|---|---|---|---|---|
| 1 | 比赛 slug 与全名 | name-that-llm | 会议资料 | [[fetch:https://www.kaggle.com/competitions/name-that-llm]] 读官方页 Overview | 待核实 |
| 2 | 比赛截止时间 | 2027-01-14 | 会议资料 | 同上，核 Deadline 字段 | 待核实 |
| 3 | Notebook 全名 | 《Day 1a - From Prompt to 》（截断） | 会议资料 | 从比赛页 Code 标签或搜索定位完整标题与作者 | 待核实 |
| 4 | Notebook 赞数 | 114905 | 会议资料 | 官方页 vote 数与会议资料比对；口径（总赞/当前赞）一并确认 | 待核实 |
| 5 | Notebook 许可 | 未记载 | — | 官方页 License 区块；确认是否允许复用方法/引用 | 待核实 |
| 6 | 数据集全名 | 100-llm-papers-to-explor（截断） | 会议资料 | 官方页 Datasets 标签核对 slug 全名 | 待核实 |
| 7 | 数据集许可 | 未记载 | — | 数据集页 License 区块；决定可否入库复用 | 待核实 |
| 8 | 数据集统计口径（条数/字段） | 未记载 | — | 数据集页 Data 区块读字段说明与行数 | 待核实 |
| 9 | 比赛评测指标 | 未记载 | — | 官方页 Evaluation 区块 | 待核实 |

核验红线：以上任一字段在官方页核验通过前，不得写入综述、路线映射或
对外材料；引用时必须注明「会议资料转述，待核验」。

## 3. 下一轮核验命令（可复现）

```shell
# 官方页正文抓取（走团队 websearch/net 层，结果带来源 URL）
python team/plugins/websearch.py search "kaggle name-that-llm competition"
python team/plugins/websearch.py fetch https://www.kaggle.com/competitions/name-that-llm

# 或直接用 fetch 标签
# [[fetch:https://www.kaggle.com/competitions/name-that-llm]]
# [[fetch:https://www.kaggle.com/datasets]]   # 再按 100-llm-papers 前缀检索数据集页

# 用团队浏览器打开（带登录态，可看 Code 标签）
python team/plugins/browser.py open https://www.kaggle.com/competitions/name-that-llm/code
