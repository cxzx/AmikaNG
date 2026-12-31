# DUTY-20270101-bailu | 白露岗位探针巡检（git_dirty）

## 岗位使命

白露负责测试与质量，守住分层测试、双轨评测、冻结集和泄露审计。独立评估与端到端评估不得混为一个分数；冻结集必须有版本号；训练集需要近重复审计结果；坏改动不得过关。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能：双轨评测与冻结集
- 检查标准：
  1. 独立评估与端到端评估分别报告；
  2. 冻结集有版本号；
  3. 泄露审计有结果。
- 本轮探针：`git_dirty`
- 参数：无
- 目标仓：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`、`D:\AmikaNG`

## 证据

### 岗位与探针口径

- 岗位技能卡规定，双轨评测时独立评估与端到端评估分开收集，并要求冻结集口径可复现；证据位于 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 的双轨评测技能段。
- 本轮任务明确要求执行 `git_dirty`，不得引用历史巡检报告充当证据；证据位于 `C:\Users\Terry\DoubaoWork\AmikaTest\tools\copilot-cli\smoke\prompt-22632-1798750869415.txt:9-40`。

### 真实探针尝试

已尝试执行以下仓库状态检查：

```text
$repos=@('D:\AmikaRepos\AmikaCore','D:\AmikaRepos\AmikaQinglong','D:\AmikaRepos\AmikaTeam','D:\AmikaRepos\AmikaAssistant','D:\AmikaRepos\AmikaDSH','D:\AmikaNG')
foreach($r in $repos){
  if(Test-Path -LiteralPath $r){
    git -C $r status --porcelain=v1
  }
}
