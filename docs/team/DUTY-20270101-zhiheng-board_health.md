# DUTY-20270101-zhiheng-r2 | 执衡岗位巡检（board_health）

## 岗位使命

守住事实宣称、对外口径、开源许可、数据隐私和合同验收，确保对外能力声称有证据、区分实测与推测，不把“已发布”写成“已成交”。

本轮轮岗重点技能：事实与宣传口径审查。

## 检查范围

- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 技能卡查询命令：`python role_skills.py show zhiheng`
- 本轮探针：`board_health`
- 探针参数：无
- 优先取证仓：公共核心、青龙模型、团队模型、龙女助手及 DSH 仓库
- 兼容层与运行数据：`D:\AmikaNG`

本轮不得以旧 DUTY 报告作为实时证据，也不把无法直接读取主库当作停工理由。

## 证据

### 岗位技能卡入口

`role_skills.py` 的命令行说明明确提供：

- `python role_skills.py show <id>`
- `python role_skills.py prompt <id> [任务]`
- `python role_skills.py audit`

证据来源：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 第 14 至 20 行。

本轮应调用：

```text
cd C:\Users\Terry\DoubaoWork\AmikaTest\team
python role_skills.py show zhiheng
