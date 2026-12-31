# 玄圃岗位巡检｜git_dirty｜2026-12-31

## 岗位使命

玄圃负责模型结构、微调、蒸馏、并行取舍。本轮按“Transformer 结构与位置编码”巡检：

- 理解注意力、前馈、残差、归一化与位置编码；
- 扩窗采用位置插值或外推时，核算参数量与计算量；
- 改结构必须给参数/计算量变化表和对照分数。

依据：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的 `show xuanpu` 岗位技能卡；任务入口为 `C:\Users\Terry\DoubaoWork\AmikaTest\tools\copilot-cli\smoke\prompt-22632-1798675520530.txt`。

## 检查范围

- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库兼容层：`D:\AmikaNG`
- 本轮探针：`git_dirty`，参数无

## git_dirty 真实证据

应执行：

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest\team
& C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe role_skills.py show xuanpu

$roots = @(
  'D:\AmikaRepos\AmikaCore',
  'D:\AmikaRepos\AmikaQinglong',
  'D:\AmikaRepos\AmikaTeam',
  'D:\AmikaRepos\AmikaAssistant',
  'D:\AmikaRepos\AmikaDSH'
)

foreach ($r in $roots) {
  if (Test-Path $r) {
    Set-Location $r
    Write-Output "[$r]"
    git --no-pager status --short --branch
  } else {
    Write-Output "[$r] MISSING"
  }
}
