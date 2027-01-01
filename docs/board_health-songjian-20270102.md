# 松间岗位巡检｜board_health

## 岗位使命

松间负责知识库分块与索引、RAG 引用与忠实度、技术文档结构与版本一致，以及检索质量评测。当前轮岗的唯一职责是执行 `board_health`，并按检索命中率、答案忠实度、答案相关性分别取证，不把整体效果写成单一结论。

## 检查范围

- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位技能：松间（`songjian`）的检索质量评测
- 探针：`board_health`，参数：无
- 时间：2027-01-02
- 仓库职责：
  - 公共核心：`D:\AmikaRepos\AmikaCore`
  - 青龙模型：`D:\AmikaRepos\AmikaQinglong`
  - 团队模型：`D:\AmikaRepos\AmikaTeam`
  - 龙女助手：`D:\AmikaRepos\AmikaAssistant`
  - DSH 版：`D:\AmikaRepos\AmikaDSH`

## 结论

本轮巡检未取得真实 `board_health` 数值。宿主在执行本机读取、搜索和探针命令时拒绝了交互授权，因此样本数、检索命中率、答案忠实度、答案相关性和失败样例均标记为“未验证”，不能声称巡检通过或通过不了。

## 证据

### 已实测

尝试读取任务指定的岗位技能文件：

```text
Get-Content -LiteralPath 'C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py' -Raw
