# T284｜后端对外调用超时与降级诊断

## 结论

慢上游会拖住后端请求链路。当前证据不能证明每个调用都缺少超时或重试，但可以确认缺少统一、可复核的外部调用预算：

- 连接超时、读取超时、整条链路 deadline 未形成统一约束。
- 重试次数、幂等性、退避和熔断缺少统一契约。
- 超时与上游失败后的降级返回值没有统一口径。
- 仓库已拆分到多个独立仓库，调用清单必须跨仓复核。

本轮只交诊断方案，不改源码、不新增测试、不访问第三方凭据。

## 根因证据

| 调用点 | 可核验证据 | 判定 |
|---|---|---|
| 团队网页搜索 | `D:\AmikaRepos\AmikaTeam\team\plugins\websearch.py` 中 `_fetch(url, timeout=20)` 调用 `net.open_url(url, timeout=timeout, ...)` | 快照确认存在单次超时参数；重试上限、整链 deadline 和降级返回值未随快照提供，标记为待核实 |
| 学术入口 | 快照列出 `C:\Users\Terry\DoubaoWork\AmikaTest\team\tools\xueshu789.py`；源码片段被截断 | 外部调用实现、超时和重试语义未核实，不记录账号、密码或未看到的函数 |
| 公共核心、青龙、团队、龙女助手、DSH | 项目快照确认五个拆分仓已存在 | 不允许只在主库或兼容层搜索，必须逐仓执行调用检索 |

根因分级：

1. **已确认**：至少一个外部调用封装暴露单独的超时参数。
2. **待核实**：调用点是否存在重试；快照未提供完整代码。
3. **待核实**：超时是否有最终降级值；快照未提供调用方兜底逻辑。
4. **待核实**：整体调用清单；仓库拆分后不能用一个路径代表全部后端代码。

## 最小修复方案

### 统一外部调用契约

在共享核心或按仓职责建立统一 HTTP 封装；各仓调用方只传接口策略。

| 字段 | 要求 |
|---|---|
| `connect_timeout` | 连接阶段上限 |
| `read_timeout` | 响应首包及读取阶段上限 |
| `deadline` | 整条后端链路共享的剩余时间预算 |
| `retries` | 最大重试次数；总尝试次数固定为 `1 + retries` |
| `retry_backoff` | 仅用于幂等且安全的操作 |
| `fallback` | 超时或重试耗尽后的结构化降级值 |
| `error_type` | 区分超时、不可用、鉴权、限流和业务拒绝 |

精确超时值由线上 P95、P99 和用户可接受延迟决定，本轮不凭空补数字。

### 重试规则

- 读操作可最多重试一次；只重试幂等操作。
- 写操作默认不重试。
- 只有存在幂等键、去重 ID 或服务端可验证去重时才允许重试写操作。
- 限流响应遵循上游 `Retry-After` 或退避策略。
- 鉴权、参数校验和业务拒绝不重试。
- 流式接口分别监控首包超时、无数据间隔和整次流最大时长。
- 重试耗尽后立即进入降级，不继续串联重试。

### 降级返回值

| 场景 | 降级值 | 服务语义 |
|---|---|---|
| 可选搜索不可用 | `{"available":false,"items":[],"reason":"upstream_unavailable"}` | 主流程可继续；接口仍按既有规范返回 |
| 可选增强能力超时 | 关闭增强字段，不阻断主流程 | 保持主响应成功 |
| 必需能力超时 | 返回明确不可用状态 | 按既有错误规范返回 `503` 或 `504` |
| 鉴权或参数错误 | 返回脱敏业务错误，不降级成功 | 保持 `401/403/4xx` |
| 限流且重试耗尽 | 返回限流或上游不可用状态 | 不伪装成成功 |

降级必须记录并监控：

- 调用名和仓库。
- 超时阶段：连接、首包、读取或整体 deadline。
- 耗时。
- 已执行重试次数。
- 降级分支。
- 不打印密钥、完整请求体或用户原始内容。

### 最小代码片段

落地前必须核对真实函数签名；以下片段只定义规范，不代表仓库现有实现。

```python
from dataclasses import dataclass
from typing import Callable, Optional, TypeVar

T = TypeVar("T")


@dataclass(frozen=True)
class OutboundPolicy:
    connect_timeout: float
    read_timeout: float
    retries: int


def call_with_budget(
    operation: Callable[[], T],
    policy: OutboundPolicy,
    fallback: Callable[[BaseException], Optional[T]],
) -> T:
    last_error: Optional[BaseException] = None

    for attempt in range(1 + policy.retries):
        try:
            return operation()
        except TimeoutError as exc:
            last_error = exc
        except Exception:
            raise

        if attempt >= policy.retries:
            break

    fallback_value = fallback(
        last_error or TimeoutError("outbound call failed")
    )
    if fallback_value is None:
        raise last_error or TimeoutError("outbound call failed")
    return fallback_value
