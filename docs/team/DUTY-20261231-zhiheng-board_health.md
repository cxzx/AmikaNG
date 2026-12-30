# DUTY-20261231-zhiheng-r2｜执衡岗位巡检（board_health）

## 岗位使命
守住数据隐私、合规清洗、事实宣称和合同验收；本轮轮岗重点是只采必要数据，训练语料进行 PII 模式去除与来源合规检查，不将用户隐私写入语料或对外输出。

## 检查范围
- 岗位技能：数据隐私与合规清洗。
- 验收标准：有敏感信息删除清单与抽检结果；用户数据不外泄。
- 本轮探针：`board_health`，参数：无。
- 取证范围：优先团队、合规、看板及拆分仓资料，不把 `D:\AmikaNG` 不可访问当作阻塞。

## 证据
尝试执行：

```text
Set-Location 'C:\Users\Terry\DoubaoWork\AmikaTest\team'
python .\role_skills.py show zhiheng
