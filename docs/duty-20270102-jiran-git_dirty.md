# DUTY-20270102-jiran · 计然（CFO）岗位探针巡检报告（git_dirty）

## 一、岗位使命

把每一笔钱、每一度算力、每一份收入算清楚，只认凭证，不靠感觉。

本轮轮岗重点为「预算均摊与告警」：按剩余天数和余额算每日额度，设置告警线与硬停线，执行周/月对账并归档凭证。验收口径为：

- 日额度可复核；
- 超线有记录；
- 不凭空报余额。

依据：L1 任务给出的轮岗技能说明。`team/role_skills.py` 本轮只读快照在 `changeng` 技能段之前截断，未展示 `jiran` 技能卡，因此不把本报告中的预算模板冒充为 `python role_skills.py show jiran` 的真实输出。

## 二、检查范围

按 L1 给出的拆分后口径，检查对象应覆盖：

- `D:\AmikaNG`：主库、总入口、兼容层、运行数据与文档目录；
- `D:\AmikaRepos\AmikaCore`：公共核心；
- `D:\AmikaRepos\AmikaQinglong`：青龙模型；
- `D:\AmikaRepos\AmikaTeam`：团队模型；
- `D:\AmikaRepos\AmikaAssistant`：龙女助手；
- `D:\AmikaRepos\AmikaDSH`：DSH 版。

本轮探针定义为 `git_dirty`，参数无。职责相关财务检查范围还应包括预算配置、支出流水、收入台账与凭证，但这些文件本轮未读取，不对其余额、余额日期、日额度或告警状态作事实陈述。

## 三、证据

### 3.1 探针真实执行情况

**本轮探针状态：未验证。**

本轮适用「纯模型推理服务」约束：只进行一次推理，不写 `[[shell:]]` 等工具标签。因此调度器未在本轮为本报告回贴 `git_dirty` 的 stdout、stderr 或退出码。本报告不引用历史 DUTY 报告充当本轮证据，也不把「待执行命令」写成「已执行结果」。

以下命令仅供后续真实执行，**不是已执行输出**：

```text
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py
C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe team\probes\git_dirty.py --json
