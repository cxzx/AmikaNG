# 格物岗位巡检｜board_health × 科研台账与实验条件｜DUTY-20270101-gewu-r2

## 岗位使命
把科研课题立得可证伪、基线复现得住、实验条件记得全、迁移评估有边界。
本轮重点技能：科研台账与实验条件——登记版本、数据、超参、算力、结果、结论与失败样例，支持别人接手。

## 检查标准（来自 L1）
1. 台账可检索；2. 实验能复现；3. 失败也有记录。

## 检查范围
- 优先：D:\AmikaRepos\AmikaQinglong、D:\AmikaRepos\AmikaCore（科研职责对应拆分仓）
- 辅助：D:\AmikaNG（主库/文档/运行数据）
- 台账候选路径：experiments/ledger/、experiments/baselines/【未验证，本轮未取证】

## 探针命令（board_health，参数：无）
本轮为纯推理注入，以下命令未在本轮执行，输出一律标「未验证·待执行」：

[[shell:cd C:\Users\Terry\DoubaoWork\AmikaTest && python team\role_skills.py show gewu]]
[[shell:cd C:\Users\Terry\DoubaoWork\AmikaTest && python team\role_skills.py selftest gewu]]

预期真实输出 = 技能卡「科研台账与实验条件」的 method/step/check/test/key 六字段。
未执行原因：L1 末段限定禁止工具标签；已按口径照贴命令原文，不编造输出。

## 证据
| 证据 | 等级 | 出处 |
|---|---|---|
| role_skills.py CLI 契约（show/selftest/audit/write） | A | team/role_skills.py L17–L24（调度器只读快照） |
| 本轮技能方法与验收标准 | A | L1 任务文本（来源 S25/S27） |
| board_health 真实输出 | 未验证 | 未执行 |
| experiments/ledger/ 是否存在 | 未验证 | 未取证 |

## 问题清单
1. 台账无固定字段载体（验收1 不满足）【未验证：路径未取证】
2. 失败样例无登记字段（验收3 不满足）【推断】
3. 实验条件快照（git HEAD/python 版本/GPU）无固定采集命令（验收2 无法核对）【推断】

## 下一步动作（下轮有执行权时）
1. 运行 experiments/ledger/init_ledger.py 生成台账骨架 + condition_snapshot.json；
2. 运行 role_skills.py show gewu / selftest gewu 取 A 级证据；
3. 在五拆分仓逐仓取 git status 与基线文件清单，补齐本轮未验证项。

## 自检结果
- 与已有工作差异：上轮（r2-r1/board_health）交付假设卡+安全取证脚本被指「缺台账口径」；本轮新增台账模板与实验条件快照字段，失败样例为必填。
- 结论均指到文件/命令原文，无裸断言；推断与未验证已分开标注。
