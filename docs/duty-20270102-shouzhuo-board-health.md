# DUTY-20270102-shouzhuo-r2｜守拙岗位巡检（board_health）

巡检日期：2027-01-02  
巡检人：守拙（行政与运营支持负责人）

## 岗位使命

为行政与运营事务建立可追溯、可核验、最小必要披露的流程：

- 负责日常运营支持、事务与公文流转、后勤与资产保障、跨部门协调、会议与日程统筹。
- 对外发送前执行最小必要脱敏；手机号、邮箱、证件号、内部路径和令牌不得外发。
- 敏感操作必须保留来源、用途、执行命令与真实结果。
- 岗位巡检以真实探针、真实文件或真实日志为证据，不以历史巡检报告代替本轮证据。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位 skill：`python role_skills.py show shouzhuo`
- 本轮探针：`python team/probes/board_health.py`
- 已提供的探针快照：`C:\Users\Terry\DoubaoWork\AmikaTest\team\outbox\DUTY_20270101_qinglan_r2_r1\team\probes\board_health.py`
- 检查标准：外发内容不含敏感信息；敏感操作有记录。

## 本轮探针

本轮必须执行的探针命令：

```text
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest\team
python .\probes\board_health.py
