# DUTY-20270101-xinhui | 薪火岗位探针巡检（git_dirty）

## 岗位使命
把论文实验做成可复现、有对照、有归因、有台账的工程。本轮以「对照与消融设计」技能巡检仓库脏状态，检查基线与消融变量是否混入未记录改动。

岗位技能要求：定基线、只改一个变量、控制其他变量、多 seed 复现，并报告均值、方差与样本量。验收标准：能说明提升来自哪个变量，且有方差与对照。

## 检查范围
- 岗位技能入口：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能卡：`python role_skills.py show xinhui`
- 探针：`git_dirty`，参数：无
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库兼容层：`D:\AmikaNG`

## 证据

### 岗位技能卡
任务快照提供的岗位技能为「对照与消融设计」；实时执行 `python role_skills.py show xinhui` 未取得输出，故标为未验证。

### 探针命令
```text
$repos=@('D:\AmikaRepos\AmikaCore','D:\AmikaRepos\AmikaQinglong','D:\AmikaRepos\AmikaTeam','D:\AmikaRepos\AmikaAssistant','D:\AmikaRepos\AmikaDSH','D:\AmikaNG','C:\Users\Terry\DoubaoWork\AmikaTest')
foreach($r in $repos){
  if(Test-Path -LiteralPath $r){
    Write-Output "### $r"
    git -C $r status --porcelain=v1 2>&1
  } else {
    Write-Output "### $r"
    Write-Output "NOT_FOUND"
  }
}
