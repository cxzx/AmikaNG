# T276｜交互走查：最近 20 次真实对话体验问题分类

## 结论（当前轮）
- **真实计数：未验证。** 本轮调度器快照只含 L2 资料摘录（xueshu789 工具 / secrets / websearch.py），未包含任何对话记录文件。依据 L0 规则 2/3，不编造数字。
- 已交付可复跑工具 `scripts/classify_dialog_issues.py` + 测试 `tests/test_classify_dialog_issues.py`，一旦给出对话数据路径，一条命令出真实分类计数与 top3。

## 证据
- 快照内容：`team/tools/xueshu789.py`、`team/secrets/xueshu789.json`、`D:\AmikaRepos\AmikaTeam\team\plugins\websearch.py`（均为 L2 只读摘录）。
- 对话记录候选路径（待核实，未在本轮快照中出现）：`team/outbox/`、journal、transcript 存储。需要调度器贴出或允许 [[list:]] 确认。

## 复跑方式
```bash
python scripts/classify_dialog_issues.py <对话目录或文件> --top 3
