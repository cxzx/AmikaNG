# 科研线周报 · 2026-12-30（T263）

## 结论
本周科研线 4 人进展**无可用证据**：本轮只读快照未包含任何成员任务记录/日志/提交统计。
所有成员栏位标「待核实」，不编造。问题定性：缺统一进展账本，而非个别空转（空转判定无基线，暂缓）。

## 已核实事实
| 证据 | 位置 |
|---|---|
| 学术入口工具 | team/tools/xueshu789.py（list/login/entry/open） |
| 联网搜索插件 | AmikaTeam/team/plugins/websearch.py（DuckDuckGo/Bing，带来源 URL） |
| 文献检索脚本 | tools/lit_search.py（PubMed/Europe PMC/arXiv/OpenAlex/Crossref 五源合并） |
| 本地语料 | data/medical/cn（15 份）、data/medical/en（11 份）、docs/academic/ 模板 |

## 成员进展账（待填，禁止凭印象填写）
| 成员 | 在做什么 | 进展数字 | 卡点 | 需谁配合 | 证据路径 |
|---|---|---|---|---|---|
| 待确认 | 待核实 | 待核实 | 待核实 | 待核实 | 未找到 |
| 待确认 | 待核实 | 待核实 | 待核实 | 待核实 | 未找到 |
| 待确认 | 待核实 | 待核实 | 待核实 | 待核实 | 未找到 |
| 待确认 | 待核实 | 待核实 | 待核实 | 待核实 | 未找到 |

## 空转点名
无法做出：无提交统计基线。下周用以下命令取数（各拆分仓根目录）：
git log --since="7 days ago" --oneline --author=<成员>

## 下周任务
1. 每人每日向 team/daily/ 追加一行：做什么/数字/卡点/@配合人。
2. 五仓 git log 统计作为空转客观判据，周五汇总进本文件。
3. 引用链补齐：python tools/lit_search.py <关键词> --json，落 docs/academic/，每条带 DOI/URL；站内库走 tools/xueshu789.py list / entry <id>（凭据不外传）。
4. 龙女表情动作协议与 AmikaAssistant 驱动层核对（承接 12-30 standup 卡点，未验证项）。

## 风险
- 成员名单未在本轮资料中出现，4 人指谁需 HR（知微）确认——待核实。
- 凭据文件含敏感信息，任何汇总不得引用其内容（依据 secrets 文件自带 note）。
