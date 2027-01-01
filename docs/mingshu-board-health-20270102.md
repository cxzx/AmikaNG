# 明枢岗位巡检：board_health（2027-01-02）

## 岗位使命
明枢负责把目标拆成可交付账，按资源与风险排序，保证团队不停摆、不虚报；本轮按“跨岗协调与危机决策”分类卡点，要求会议结论、责任人和时限齐全，超过时限自动升级。

## 检查范围
- 岗位技能：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`，本轮技能“跨岗协调与危机决策”。
- 探针：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`
- 探针参数：无。
- 看板目录口径：探针候选目录为 `team/board`、`team/data`、`team`。
- 过期阈值：`STALE_SECONDS = 24 * 3600`。
- 仓库范围：主库/兼容层及拆分仓口径已由任务定义；本轮不得用无法访问主库作为阻塞理由。

## 证据

### 岗位技能口径
任务注入的明枢技能卡要求：
- 卡点分类：缺人、缺数据、缺权限、口径冲突、外部依赖。
- 最短解：先定议题与时限，请相关人带证据。
- 决策落地：会上定结论、责任人和时限，散会落纪要并改看板。
- 超时升级：会议时限过期后自动升级。

证据等级：A（任务附件原文直接给出）。

### board_health 探针静态证据
注入快照中的 `board_health.py` 定义了以下逻辑：
- `_load_entries()` 只遍历候选目录下的顶层 `*.json`，只收纳含 `kind`、`scope` 或 `title` 字段的条目。
- `_summary()` 只检查数值型 `ts`、`time` 或 `created` 时间戳；超过 `24 * 3600` 秒记为过期。
- 正常输出为一行 JSON：`probe`、`ok`、`entries`、`stale`、`stale_files`、`checked_at`。
- 无数据文件时应明确返回非失败状态，而不是异常退出。

证据等级：A（只读快照直接提供完整探针源码）。

### 本轮运行证据
尝试运行岗位技能卡命令时，执行环境返回：

```text
Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it.
