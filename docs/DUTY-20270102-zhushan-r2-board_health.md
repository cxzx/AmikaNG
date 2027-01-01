# DUTY-20270102-zhushan-r2｜铸山岗位巡检（board_health）

**结论（先行）**：未通过准出门。本轮 `board_health` 探针执行被运行环境拒绝，未取得实时 JSON 输出，不得据此宣称看板健康。

## 岗位使命

铸山负责交付与发版质量闸门：发版必须有可执行清单、回归证据、回滚方案和故障归因。本轮重点按“现象 → 影响 → 根因 → 修复 → 回归 → 预防”复盘生产故障，并区分触发因素与根本原因。

## 棹查范围

- 岗位：铸山（开发负责人（交付与发版））
- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py show zhushan`
- 探针：`C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py`
- 探针参数：无
- 本轮只读证据：探针源快照、岗位技能入口、真实命令拒绝原文
- 历史 DUTY、standup 和记忆不作为本轮证据

## 证据

### 岗位技能入口

`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 给出：

```text
python role_skills.py show <id>
python role_skills.py show zhushan
