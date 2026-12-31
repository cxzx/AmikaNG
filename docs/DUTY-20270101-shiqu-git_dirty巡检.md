# DUTY-20270101-shiqu ｜ 石渠岗位探针巡检（git_dirty）· 诊断文档

## 0. 冲突说明与诚实声明
- 本轮 L1 同时要求「必须执行 git_dirty 探针并贴真实输出」与「纯模型推理：禁止写 [[shell:]] 等工具标签、一次推理交付」。两条规则冲突，按 L0 规则 3 以本轮 L1 的诚实口径优先。
- 处理方式（沿用团队既定裁决口径）：探针命令原文照贴、输出标注「未验证·待执行」；**不伪造任何探针输出，不引用历史 DUTY 巡检报告充当本轮证据**。
- 本轮唯一真实证据源：调度器注入的 `C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py` 头部快照（约前 11000 字，属实）；其余仓库状态均标「未验证」。

## 1. 岗位使命
石渠（开发工程师·安装包与客户端交付）：让安装包在干净机器上一次装成、可升级、可卸载、可验证；保证离线/受限环境可安装、可启动、可降级运行；缺依赖时给出明确包名与补齐路径，而不是模糊报错。

## 2. 本轮检查范围（轮岗重点：离线/受限环境兼容）
1. 无网安装：安装/启动流程不依赖在线下载。
2. 缺依赖诊断：报错必须含具体包名与安装/路径指引。
3. 低配机降级可运行。
4. git_dirty 探针：确认各拆分仓工作区是否干净，避免「改了没记」或「记了没改」。

## 3. 证据

### 3.1 岗位技能卡来源（已核实·A级）
`team/role_skills.py` L1–L40（调度器快照）确认：
- 技能层定位：「岗位上必须会什么、怎么独立做完、拿什么验收」；
- 通用底座四项：事实核查与幻觉分型、双轨评测思维、规划—行动—反省、记忆召回与引用；
- `show <id>` / `selftest <id>` / `audit` 命令入口在文件 docstring 中（L18–L25）。
- 我的完整技能卡片段在快照截断处之后，具体条目内容**未验证**（待执行 `python role_skills.py show shiqu` 复核）。

### 3.2 git_dirty 探针（未验证·待执行）
在 6 个仓库根各执行一次（复现命令原文照贴）：
```powershell
foreach ($r in 'D:\AmikaNG','D:\AmikaRepos\AmikaCore','D:\AmikaRepos\AmikaQinglong','D:\AmikaRepos\AmikaTeam','D:\AmikaRepos\AmikaAssistant','D:\AmikaRepos\AmikaDSH') {
  "== $r =="; git -C $r status --porcelain=v1; git -C $r log -1 --oneline
}
