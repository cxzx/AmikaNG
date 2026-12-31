# DUTY-20270101-songjian | 松间岗位探针巡检（git_dirty）

## 岗位使命

松间负责知识库进得去、查得到、答得准、引得到原文，确保文档不前后打架。

本轮岗位技能依据：RAG 引用与忠实度。

- 回答必须带出处；无出处就拒答或标不知道。
- 区分“忠于材料”与“事实正确”，材料冲突单列。
- 抽检答案每条引用可点回原文；无出处回答比例为 0。
- 检查方法：先检索后生成；关键句挂引用；引用与结论一致；无支撑内容删去。

## 检查范围

- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库、总入口、兼容层与运行数据、文档目录：`D:\AmikaNG`

本轮探针参数：无。

## 本轮探针与真实输出

目标：读取松间技能卡，并依次检查上述仓库的 `.git` 状态与 `git status --porcelain=v1 -b`。

真实执行输出：

```text
Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or retry an alternative that does not require this permission.
