# 明枢岗位探针巡检：board_health

巡检日期：2027-01-01
任务：DUTY-20270101-mingshu-r2
岗位：首席执行官（CEO·全权）
本轮轮岗重点技能：验收门与复盘——用双轨评测与证据核验验收，不只看「完成」状态；复盘只看可改变下次的内容。

## 岗位使命

把目标拆成能交付的账，按资源与风险排序，保证团队不停摆、不虚报。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位：`mingshu`，本轮重点技能：「验收门与复盘」（方法：任务收工查验收物→查数字出处与复现命令→写做对/做错/下次改法；验收：验收附证据；复盘能改进行动而非复述过程）
- 本轮探针：`board_health`（参数：无）
- 目标范围：D:\AmikaNG（主库/文档/运行数据）及拆分仓 D:\AmikaRepos\{AmikaCore, AmikaQinglong, AmikaTeam, AmikaAssistant, AmikaDSH}
- 团队事实库口径：任务板健康与否要看「任务是否从 pending → doing → done 且验收物真实落盘」，而非仅看状态字段被改为 done。

## 探针命令（原文照贴）与输出声明

```text
python -c "import json,sys; print(json.dumps({'probe':'board_health','date':'2027-01-01'}, ensure_ascii=False))"
