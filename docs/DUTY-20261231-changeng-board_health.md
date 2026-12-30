# 长庚岗位巡检：board_health

## 岗位使命
让后端检索与记忆服务边界清晰、上下文预算可控、结果可追溯、P95 延迟可测，并能稳定处理截断、缓存和重排。

## 检查范围
- 岗位技能卡：`C:\Users\Terry\DoubaoWork\AmikaTest\team\role_skills.py`
- 岗位重点：检索与记忆服务化
- 检查标准：来源、超预算稳定截断、P95 延迟
- 探针：`board_health`，参数：无
- 目标仓：
  - `D:\AmikaRepos\AmikaCore`
  - `D:\AmikaRepos\AmikaQinglong`
  - `D:\AmikaRepos\AmikaTeam`
  - `D:\AmikaRepos\AmikaAssistant`
  - `D:\AmikaRepos\AmikaDSH`
  - `D:\AmikaNG`

## 探针执行结论
本轮未得到可作为证据的 `board_health` 真实输出。

真实环境限制：
- 已尝试执行本机会话命令，返回：`Permission denied because no interactive user response was available.`
- 因此不能据此声称探针已通过、失败或存在健康告警。
- 不引用旧 DUTY 报告或历史巡检结论充当本轮证据。

**ProbeStatus：未实测（环境权限拦截）**  
**no_related_results：true（未伪造相关结果）**

## 已实测证据
- `C:\Users\Terry\DoubaoWork\AmikaTest\tools\copilot-cli\smoke\prompt-22632-1798674922596.txt` 中的 L1 已明确要求本轮执行 `board_health`。
- 同一文件中已明确岗位验收标准为：返回来源、超预算稳定截断、P95 延迟可测。
- 当前会话对命令执行工具的真实调用被拒绝，原文限制已记录为 `Permission denied because no interactive user response was available.`
- 提供的只读快照未包含任一拆分仓的检索、记忆、缓存或延迟实现。

## 问题清单

### 1. P95 延迟口径缺失
**状态：未验证**
- 证据：本轮快照没有延迟日志、计时实现或 P95 聚合命令。
- 风险：无法判断检索、重排、截断和缓存链路是否满足延迟目标。
- 下一步：先在目标仓运行同一脚本，将 `p95_ms`、样本数和复现命令写入结果。

### 2. 来源与超预算截断证据不足
**状态：推断**
- 岗位技能要求检索结果携带来源，超预算时不能丢关键上下文。
- 当前快照未找到对应实现、测试或真实输出，无法确认现状。
- 重启条件：在拆分仓找到检索入口、预算截断函数及来源字段后补测。

### 3. 无实时热点缓存证据
**状态：未验证**
- 快照未提供缓存命中率、键策略、TTL 或热点指标。
- 风险：重复检索可能造成可避免的延迟和资源消耗。
- 重启条件：执行最小探针并核对缓存命中、未命中及容量数据。

## 最小改进行动
已提供的脚本是立即可执行的最小探针：

```text
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/patrol_board_health.ps1
