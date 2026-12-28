# Trace Schema（T587 · Anthropic 遥测口径）

## 存储格式
- 位置：`logs/traces.jsonl`（每行一个 JSON 对象，UTF-8）
- 轮转：按天，`logs/traces-YYYYMMDD.jsonl`，主文件仅当天追加

## 行结构（对齐 OpenTelemetry semantic conventions，参见 anthropics/claude-code-monitoring-guide）

### span: llm.usage（来源：team/logs/usage.jsonl）
| 字段 | 类型 | 映射 |
|---|---|---|
| trace_id | string | `usage-{day}-{member}-{seq}` |
| ts | string | `span.start_time`（ISO8601） |
| kind | string | 固定 `"span"` |
| name | string | 固定 `"llm.usage"` |
| member | string | `gen_ai.agent.id` |
| model | string | `gen_ai.request.model` |
| prompt_tokens | int | `gen_ai.usage.prompt_tokens` |
| completion_tokens | int | `gen_ai.usage.completion_tokens` |
| total_tokens | int | `gen_ai.usage.total_tokens` |
| cost_yuan | float | `llm.cost.yuan`（自定义属性） |
| tag | string | `session.tag`（自定义属性） |

### event: dispatch / loop_start（来源：team/logs/journal.jsonl）
| 字段 | 类型 | 映射 |
|---|---|---|
| trace_id | string | `journal-{member}-{seq}` |
| ts | string | `event.time` |
| kind | string | 固定 `"event"` |
| name | string | `event.name`（= 原 event 字段） |
| seconds | float? | `duration.s`（仅 dispatch 有） |
| out | string? | `artifact.path`（仅 dispatch 有） |
| tag | string | `session.tag` |

## 评测指标（trace_eval 消费用）
1. `dispatch_seconds_p50/p95`：event dispatch 的 seconds 分布
2. `daily_cost_yuan`：llm.usage cost_yuan 按日汇总
3. `token_ratio`：completion/prompt 按成员分布

## 回填
`python scripts/backfill_trace.py --usage team/logs/usage.jsonl --journal team/logs/journal.jsonl --out logs/traces.jsonl`
