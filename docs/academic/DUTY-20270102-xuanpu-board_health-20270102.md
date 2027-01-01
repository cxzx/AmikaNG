# 玄圃岗位探针巡检｜board_health｜2027-01-02

## 岗位使命

玄圃负责把模型结构、微调、蒸馏、并行策略和资源取舍算清楚，要求结论能指向文件、命令、日志或可复现实验，并区分实测、推断和未验证。

本轮按“结构与并行取舍”检验：

- MoE：稀疏激活，用于在不按比例增加每次前向计算量的情况下增大模型容量。
- DP：解决数据吞吐并行问题。
- TP：解决单层参数或激活无法装入单设备的问题。
- PP：解决跨层模型切分问题。
- ZeRO：解决训练优化器状态、梯度和参数的显存分片问题。
- 小模型单卡优先检查点、梯度累积或参数高效微调，而不是直接引入多卡并行。

验收要求是：能说明当前规模为何不用某方案，并为取舍给出数字依据。

## 检查范围

按仓库职责拆分口径，本轮应优先取证：

1. `D:\AmikaRepos\AmikaCore`：公共核心与并行/显存基础设施。
2. `D:\AmikaRepos\AmikaQinglong`：青龙模型结构、训练和推理配置。
3. `D:\AmikaRepos\AmikaTeam`：岗位技能、看板和巡检探针。
4. `D:\AmikaRepos\AmikaAssistant`：龙女助手侧运行职责。
5. `D:\AmikaRepos\AmikaDSH`：DSH 适配与部署。
6. `D:\AmikaNG`：主入口、兼容层、运行数据和文档，不作为唯一源码依据。

本轮探针：

- 名称：`board_health`
- 参数：无
- 实施文件：`C:\Users\Terry\DoubaoWork\AmikaTest\team\probes\board_health.py`
- 职位技能卡：在 `C:\Users\Terry\DoubaoWork\AmikaTest\team` 运行 `python role_skills.py show xuanpu`

## 本轮真实执行状态

本轮没有获得可确认的 shell/探针进程输出，因此以下不记作已实测：

```text
探针真实输出：未取得
岗位技能卡真实输出：未取得
仓库文件实际行号核验：未取得
拆分仓模型规模数字：未取得
显存、参数量、吞吐量基线：未取得
