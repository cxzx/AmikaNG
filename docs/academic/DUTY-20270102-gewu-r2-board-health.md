# DUTY-20270102-gewu-r2：格物岗位探针巡检（board_health）

## 结论

本轮不能判定看板健康为 PASS 或 FAIL：board_health 的真实运行输出为**未验证·未执行**。

原因是 L1 内部存在直接冲突：前段要求“必须执行本轮探针并贴真实输出”，末段【纯模型推理服务】又明确要求“只做一次推理”“不要写 `[[read:]]`/`[[shell:]]`/`[[grep:]]` 等工具标签”。本轮执行后段的单次推理约束，不伪造探针 JSON，也不引用历史 DUTY 报告充当本轮证据。

静态审查确认：注入快照中的探针实现存在三项可定位缺陷，其中“解析失败仍可能输出 ok=true”和“只看数字时间戳判过期”会影响健康结论，优先级高于一般展示优化。

## 岗位使命

把科研课题立得可证伪、基线复现得住、实验条件记得全、迁移评估有边界。

本轮轮岗重点为「方法迁移评估」，检查标准来自 L1：

- 迁移有边界与成本。
- 不宣称未验证能力。
- 不引用第三方源码。

## 检查范围

- 岗位职责文件：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`。
  - 已核对调度器注入快照前 11000 字：文档说明其内容为 29 份 PDF 的方法、指标、结构思想的 clean-room 提炼，不引用、不复制原文代码。
  - 已核对命令行契约快照：`show <id>`、`selftest <id>`、`audit` 等入口存在。
  - `python role_skills.py show gewu` **本轮未执行**；格物完整技能卡只采用 L1 正文注入内容，其余字段标未验证。
- 探针文件：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`。
  - 调度器给出全文 1806 字，以下行号按该快照从 1 起计。
  - 注意：快照实际路径位于 `team/outbox/...` 任务副本下，不在 `team/probes/` 正式路径。正式路径是否存在同版文件：**未验证**。
- 看板数据目录与条目数量：**未验证**，因为没有执行探针或目录读取。
- 仓库范围按拆分口径理解：主库/兼容层 `D:\AmikaNG`，以及 AmikaCore、AmikaQinglong、AmikaTeam、AmikaAssistant、AmikaDSH 五个拆分仓。本探针是团队看板数据巡检，不需要以六个源码仓 git 状态替代 board_health。

## 证据

### E1：探针位置与扫描目录绑定关系（静态快照事实，证据级 A）

`board_health.py` L16–L19：

```python
HERE = Path(__file__).resolve().parent
# 候选数据目录：看板条目可能落盘的位置（存在才读，缺了不算失败）
CANDIDATE_DIRS = [HERE.parent / "board", HERE.parent / "data", HERE.parent]
STALE_SECONDS = 24 * 3600  # 认领超过 24h 视为过期（口径来源：云迟台账规则）
