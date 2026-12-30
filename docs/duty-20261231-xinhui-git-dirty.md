# DUTY-20261231-xinhui | 薪火岗位探针巡检（git_dirty）

## 岗位使命
薪火负责科研工程师工作，重点是论文复现与实验：固定种子、数据划分、配置快照、依赖版本、一键重跑，以及检查点可续训。验收标准是同配置可重跑出接近指标，失败能定位到具体步骤。

## 检查范围
本轮只执行 `git_dirty` 探针，不引用历史巡检报告充当证据。

目标仓：
- 公共核心：`D:\AmikaRepos\AmikaCore`
- 青龙模型：`D:\AmikaRepos\AmikaQinglong`
- 团队模型：`D:\AmikaRepos\AmikaTeam`
- 龙女助手：`D:\AmikaRepos\AmikaAssistant`
- DSH 版：`D:\AmikaRepos\AmikaDSH`
- 主库/兼容层/运行数据：`D:\AmikaNG`

## 已实测证据
真实执行尝试被当前运行环境拒绝；没有获得仓库探针输出。

```text
Permission denied because no interactive user response was available. Retry in an interactive session so the user can approve it, or retry with an alternative that does not require this permission.
