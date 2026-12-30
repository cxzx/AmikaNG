# T211 后端对外调用超时与降级诊断方案

## 结论

慢上游拖长整条请求链路的根因是：后端出站调用缺少统一、可核实的超时、重试上限和降级契约。当前无法证明所有 HTTP、模型、数据库或子进程调用都会在有界时间内返回。

本轮只交付诊断方案，不改源码。仓库源码取证因工具权限未完成；具体调用点、现有超时参数和降级值均标为待核实，不作为已发现事实。

## 证据

| 证据 | 来源 | 当前结论 |
|---|---|---|
| 慢上游会把请求吊死 | `prompt-88644-1798633716349.txt`，【L1 任务】 | 根因场景已明确，尚无慢调用日志或复现数据 |
| 本轮只交诊断方案，不改源码 | 同一任务的【自动裁决状态】 | 当前交付边界正确 |
| 仓库已拆分为 AmikaCore、AmikaQinglong、AmikaTeam、AmikaAssistant、AmikaDSH 和 AmikaNG | 同一任务的【自己动手·硬规则】 | 取证必须按职责选择拆分仓 |
| 仓库源码索引列出入口文件和子模块，但未贴出具体调用代码 | 同一任务的【项目真实文件索引】 | 不能据文件名臆测调用点或行号 |
| 仓库读取工具返回权限错误 | 本轮真实工具错误：`Permission denied because no interactive user response was available` | 具体源码调用点未核实 |

本轮未发现可直接引用的后端调用行号，所有调用清单与修复片段均为待核实方案。

## 最小修复方案

### 1. 建立统一出站调用策略

在各拆分仓的职责边界内复用现有 HTTP、模型或协议客户端封装，统一提供：

- 连接超时；
- 读取超时或端到端超时；
- 可配置重试上限；
- 仅对幂等请求重试；
- 有上限的退避间隔；
- 超时、连接失败或上游不可用时的显式降级值；
- 调用名、耗时、重试次数和降级原因日志，不记录密钥或令牌。

示例契约：

```python
import time

def call_outbound(operation, invoke, timeout_s, *, retries=1, fallback):
    deadline = time.monotonic() + timeout_s

    for attempt in range(retries + 1):
        remaining = max(deadline - time.monotonic(), 0)
        if remaining <= 0:
            break

        try:
            return invoke(timeout_s=remaining)
        except TimeoutError:
            if attempt >= retries:
                break
        except Exception:
            raise

        time.sleep(min(0.1 * (2 ** attempt), 1.0))

    return fallback
