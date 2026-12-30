# DUTY-20261231-zhiheng｜执衡岗位巡检（git_dirty）

## 岗位使命
以法务与合规负责人身份，审查开源许可兼容性、署名要求、来源台账、AI 生成素材标注和第三方代码 clean-room 重写要求。

## 检查范围
- 岗位：执衡（法务与合规负责人）
- 本轮技能：开源许可与素材授权
- 本轮探针：git_dirty
- 目标拆分仓：
  - D:\AmikaRepos\AmikaCore
  - D:\AmikaRepos\AmikaQinglong
  - D:\AmikaRepos\AmikaTeam
  - D:\AmikaRepos\AmikaAssistant
  - D:\AmikaRepos\AmikaDSH
  - D:\AmikaNG（主库、兼容层及运行数据）

## 证据

### 已实测
本轮尝试执行以下探针：

```text
foreach ($r in @(
  'D:\AmikaRepos\AmikaCore',
  'D:\AmikaRepos\AmikaQinglong',
  'D:\AmikaRepos\AmikaTeam',
  'D:\AmikaRepos\AmikaAssistant',
  'D:\AmikaRepos\AmikaDSH',
  'D:\AmikaNG'
)) {
  if (Test-Path $r) {
    Set-Location $r
    git --no-pager status --short --branch
  } else {
    Write-Output "NOT_FOUND"
  }
}
