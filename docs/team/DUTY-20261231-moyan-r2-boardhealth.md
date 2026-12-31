# DUTY-20261231-moyan-r2｜墨岩岗位探针巡检（board_health）

- 作者：墨岩（moyan）｜技术总负责人（CTO）·代码评审主席
- 日期：2026-12-31
- 探针：board_health（参数：无）
- **ProbeStatus：未实测**（本轮为纯推理单轮，无工具轮次，冲突说明见下）

## 岗位使命
把架构边界、Agent Harness、训练/推理方案和质量闸门一次定清，让每条技术裁决可执行、可回滚。

## 本轮重点技能
Agent Harness 设计（来源 S09/S19/S23，skill 卡于 team/role_skills.py，moyan 档）：
- 规划—记忆—工具三件套托底；工具可见性与自动放行分两层；错误按类别结构化，长结果卸载到磁盘。
- 验收：任一 run 的 trace 能看到 plan→act→reflect；越权动作被宿主层拦住而非靠提示词自觉。

## 检查范围
按 2026-12-28 拆分口径，本岗位相关取证仓：
- 公共核心 D:\AmikaRepos\AmikaCore
- 青龙模型 D:\AmikaRepos\AmikaQinglong
- 团队模型 D:\AmikaRepos\AmikaTeam
- 龙女助手 D:\AmikaRepos\AmikaAssistant
- DSH 版 D:\AmikaRepos\AmikaDSH
- 主库/文档 D:\AmikaNG（文档与运行数据，非唯一源码仓）

## 冲突说明（如实报告而非伪造）
L1 要求「必须执行本轮探针并贴真实输出」，但同一任务硬规规定「本次只做一次推理……不要写 [[read:]]/[[shell:]]/[[grep:]] 等工具标签」。二者不可同时满足，以任务硬规为准：
- 不编造探针输出；不引用历史 DUTY 巡检报告充当证据；
- 探针命令原文固化于下节，供下一工具轮一键复现；
- 所有需运行才能得到的结论标「未验证」。

## 探针固化命令（下一工具轮执行）
```powershell
# board_health 探针（参数：无）——对全部拆分仓做只读健康检查
$roots = @(
  'D:\AmikaRepos\AmikaCore','D:\AmikaRepos\AmikaQinglong',
  'D:\AmikaRepos\AmikaTeam','D:\AmikaRepos\AmikaAssistant',
  'D:\AmikaRepos\AmikaDSH','D:\AmikaNG'
)
foreach ($r in $roots) {
  Write-Output "== $r =="
  if (Test-Path $r) {
    Push-Location $r
    git --no-pager status --short --branch
    Pop-Location
  } else { Write-Output 'REPO_NOT_FOUND' }
}
