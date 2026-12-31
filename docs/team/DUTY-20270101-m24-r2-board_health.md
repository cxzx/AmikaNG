# 问渠岗位巡检｜board_health｜DUTY-20270101-m24-r2

## 岗位使命
让冻结集可信、标注口径一致、指标透明、报告不混口径。本轮轮岗重点技能：**自动指标与人工抽检**——自动分数必须配人工抽样复核；记录坏样本比例与典型失败，不把自动指标当全部。检查标准：报告有自动分 + 人工抽检比例 + 坏样本统计；能解释差异。

## 冲突声明
L1 前段要求「执行 board_health 探针并贴真实输出」，末段限定「纯模型推理：禁止 [[shell:]] 等工具标签、一次推理交付」。按 L0 规则 3 与团队事实库既定口径：**探针命令原文照贴、输出标「未验证·待执行」，不编造探针输出，不引用历史 DUTY 巡检报告（含 12-31T02:37、01-01T00:29 等旧记录）充当本轮证据。**

## 检查范围
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`（本卡 id：`m24`/问渠；查询命令原文见下）
- 本轮探针：`board_health`（参数：无）
- 优先取证仓（按职责选）：评测与标注证据在 `D:\AmikaNG\eval\`、`D:\AmikaNG\datasets\`、`D:\AmikaNG\docs\`；拆分仓 AmikaCore / AmikaQinglong / AmikaTeam / AmikaAssistant / AmikaDSH 仅在涉及其模块指标时取数
- 不再把「无法访问 D:\AmikaNG」当作阻塞

## 探针执行（命令原文照贴，输出未验证·待执行）
```text
# 命令 1：岗位技能卡
cd C:\Users\Terry\DoubaoWork\AmikaTest\team
python role_skills.py show m24
→ 输出：未验证·待执行（本轮为纯推理交付，未获调度器回贴）

# 命令 2：board_health 探针
cd C:\Users\Terry\DoubaoWork\AmikaTest\team
python role_skills.py selftest m24
→ 输出：未验证·待执行

# 命令 3：看板健康取证
[[shell:board_health]]
→ 输出：未验证·待执行
