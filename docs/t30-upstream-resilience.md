# T30｜关键接口超时、重试与降级诊断方案

- 任务编号：T30
- 交付类型：诊断与最小修复方案（本轮不修改源码）
- 证据等级：C（部分调用点来自历史 grep 摘录，完整函数上下文与运行时配置未核实）

## 1. 结论

1. “后端所有对外调用都没有超时”不成立。已有 grep 摘录显示 `amika_ng/selfmaint.py` 与 `amika_ng/smarthome.py` 的部分 `urllib.request.urlopen` 调用传了 `timeout=float(timeout)`。
2. “慢上游把请求吊死”的确切根因**未验证**。目前证据不能区分以下四类原因：
   - 部分对外调用点漏传 `timeout`；
   - 传了 socket 级超时，但没有覆盖整条请求链路的总截止时间，重试或多跳串行调用叠加后仍拖住入口；
   - 超时后重试次数无上限，或对非幂等写操作重试，放大等待时间；
   - 超时异常未被转换为明确降级返回值，异常在请求线程内继续抛出或阻塞清理。
3. 最小修复方向：先盘点后端全部出站调用点，再统一加“单次超时 + 入口剩余预算约束的重试上限 + 分类降级返回值”，不改业务主流程结构，不全局吞异常。
4. 本轮只交本文档，不提交 `amika_ng/` 改动，避免在无完整源码依据时盲写。

## 2. 证据与出处

### 2.1 后端调用点证据（来自历史工具返回的记忆记录，行号待复核）

| 位置 | 已记录内容 | 能证明什么 | 还不能证明什么 |
|---|---|---|---|
| `amika_ng/selfmaint.py:787` 附近 | `urllib.request.urlopen(url, timeout=float(timeout))` | 该点显式传了 `timeout` | `timeout` 参数来源、默认值、外层重试与异常处理未核实 |
| `amika_ng/selfmaint.py:834/839/844` | URL 解析与下载，`urlopen` 带 `timeout` | 下载路径至少有单点超时参数 | 下载总时长、读取阶段是否可长时间挂起、失败降级返回值未核实 |
| `amika_ng/smarthome.py:269-273` | `urllib.request.Request` + `urlopen(req, timeout=float(timeout))` | 智能家居请求带 `timeout` | 第 273 行后被截断，`except` 分支与重试逻辑未核实 |
| `amika_ng/syscontrol.py:301` | grep 命中 `run_command` 的超时取值逻辑 | 子进程执行存在超时配置逻辑 | 超时默认值、超时后是否 kill 子进程并回收未核实 |

复核命令（在仓库根 `D:\AmikaNG` 执行）：

```bat
git grep -n -E "urlopen|requests\.(get|post|put|patch|delete|request)|httpx|aiohttp|subprocess\.(run|call|check_output|Popen)|urllib\.request" -- amika_ng
git grep -n -E "retry|retries|max_attempts|timeout" -- amika_ng/selfmaint.py amika_ng/smarthome.py amika_ng/syscontrol.py
