# 明枢岗位巡检｜git_dirty｜2026-12-31

## 岗位使命

把目标拆成可交付、可验收的账，按资源与风险排序，保证团队不停摆、不虚报。

岗位技能依据：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`

本轮技能为「目标拆解与资源排布」：

- 先定目标与截止。
- 列里程碑和验收物。
- 盘点可用资源。
- 明写缺口、责任人、补齐路径。
- 每项都有负责人、截止和验收标准；缺口有明写数字和补齐路径。

## 检查范围

目标拆分仓：

- `D:\AmikaRepos\AmikaCore`
- `D:\AmikaRepos\AmikaQinglong`
- `D:\AmikaRepos\AmikaTeam`
- `D:\AmikaRepos\AmikaAssistant`
- `D:\AmikaRepos\AmikaDSH`
- `D:\AmikaNG`

本轮只执行 `git_dirty`，参数为无。探针口径为逐仓执行：

```text
git --no-pager status --porcelain=v1
