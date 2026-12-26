# 智能体轨迹落盘与评测对接（T542）

> 面向：青龙研发组全体 / 后续接手评测的人
> 一句话结论：**评测不能评不存在的轨迹**。本轮把「真实执行 → 落 trace → 确定性打分」这条链打通了，
> 并落了 1 条真实样本；但样本只有一个 case，不足以宣称「评测体系已生效」。

## 1. 为什么先做落盘

Kaggle 日课（`amika_ng/selfmodel/trace_eval.py`）给的三条思想里，第一条最硬：
**可观测性是事后救火，评测是事前拦截**；而智能体是非确定性的，同一句话可能走不同工具路径，
所以只比最终文本不够，必须比「工具轨迹」。

但 `trace_eval` 是纯确定性比对器：**它只评已经跑出来的轨迹**。在 T542 之前，仓库里只有
`trace_eval` + 单测，没有任何真实 trace —— 评测体系等于空转。所以我先说清楚：
这轮补的是「喂给评测的原料」，不是「评测结论」。

## 2. 落盘设计

`team/trace_recorder.py`（参考实现同步在 `tools/trace_recorder.py`）：

| 产物 | 路径 | 用途 |
| --- | --- | --- |
| 事件流 | `team/traces/<YYYYMMDD>/<case_id>-<HHMMSS>-<pid>.jsonl` | 一行一事件：`start / tool / model / error / end` |
| 正文 | 同名 `.response.txt` | 模型最终回复原文（避免每行事件重复整段文本） |
| 索引 | `team/traces/index.jsonl` | 每条 trace 一行摘要（case、owner、工具名、字符数、耗时） |
| 评测视图 | `team/traces/latest_traces.json` | `{case_id: {tool_calls, response, metrics, model, usage}}`，直接喂 `trace_eval` |

写入复用 `journal_io.append`（加锁 + 单次 `os.write`），所以多进程同时落 trace 也不会写坏行；
**trace 里不落任何凭据**，只落模型名、token 用量、延迟。

`Recorder` 的接口刻意做成"只能记录真实发生的事"：

```python
with Recorder("ops_journal_health", task="T542", owner="yazhou", model="kimi-k3.2-flash") as rec:
    rec.tool("journal_stats", {}, ok=True, detail="good=12190 bad=0")   # 真实工具
    rec.model(text, usage={"prompt_tokens": ..., "completion_tokens": ...})  # 真实模型输出
    rec.finish(response=text)
```

没调用工具就不写 `tool_calls`，模型没回就不编 `response`。

## 3. 与 trace_eval 的对接

`trace_eval` 吃的结构（`--traces`）：

```json
{"traces": {"ops_journal_health": {"tool_calls": [{"name": "board_stats", "args": {}}], "response": "..."}}}
```

对应 case（`team/evalsets/cases_team_ops.json`）：

```json
{"id": "ops_journal_health",
 "expected_tools": [{"name": "board_stats", "args": {}}, {"name": "journal_stats", "args": {}}, {"name": "channel_health", "args": {}}],
 "mode": "in_order", "must_contain": ["journal"], "min_chars": 60, "max_chars": 1500}
```

跑法：

```
python team/trace_probe.py                      # 真实采集 + 打分
python -m amika_ng.selfmodel.trace_eval --evalset team/evalsets/cases_team_ops.json --traces team/traces/latest_traces.json
```

## 4. 已落的真实样本（2026-12-26）

`team/trace_probe.py` 跑的是三件真事，不是模拟：

| 工具 | 真实动作 | 当日结果 |
| --- | --- | --- |
| `board_stats` | 读 `team/board.json` 统计状态 | 513 个任务（done 337 / blocked 55 / doing 2 / pending 119） |
| `journal_stats` | `journal_io.stats` 扫真实日志 | 可解析 12190 行、坏行 0、待合并 spill 0 |
| `channel_health` | 打本机网关 `/v1/status` | HTTP 200（version 0.43.0） |

然后把三份真实输出交给真实模型（`kimi-k3.2-flash`，延迟 7000ms、输出 112 字）写运维简报，`trace_eval` 打分：

```
均分 1.0000｜通过率 100%｜阈值 0.8
轨迹：期望 3 / 实际 3 / 匹配 3 / 顺序 OK
```

**这个 1.0 只能说明「管道通了、能对真轨迹给确定分」**：case 的期望工具就是探针自己的调用序列，
属于自洽样本，不代表模型能力强，也不构成能力宣称。

## 5. 与调度器的钩子

不改 `run_task` 主体（分支和异常太多，改主体风险远大于包一层 `finally`）：

1. `call_model` 成功返回后，若有"当前 trace 上下文"，自动登记模型输出与真实 usage；
2. `run_task` 被包装：进入时开 `Recorder("task_<id>")` 并 `set_current`，`finally` 里清空并 `finish`。

于是值守进程每跑完一个任务就自然产出一条 `task_<id>` trace，不需要人工触发。

## 6. 顺带修的日志零丢失（T551 v2）

v1 用「独占锁 + 单次 `os.write`」解决了行交错，但锁等满 60s 抛异常会被上游 `except` 吞掉 = 丢事件。
v2 改成：

- `append` 只等 2s 拿锁；拿不到就把这条事件写进本进程专属 spill 桶
  （`journal.jsonl.spill.<pid>.<YYYYMMDDHHMM>.jsonl`，按分钟分桶），**不阻塞、不丢**；
- `merge_spill` 用 `os.replace` 原子抢占"已封口（早于当前分钟）"的桶，再加锁合并回主文件，
  坏行另存 `.bad-*.log`，成功的桶直接删除；
- `orchestrator` 的 loop 每轮调一次 `merge_spill`，`stats()` 额外报 `spill_pending`。

测试（`team/tests/test_journal_io.py`，5 个用例全过）：

| 用例 | 断言 |
| --- | --- |
| 8 进程 × 120 行并发写 | 960 行、`bad=0`、每行可解析 |
| 锁被占用时 append | 不写主文件、必落 1 个 spill 桶；封口后 `merge` 回主文件且内容完好 |
| 6 进程 × 60 行 + 期间反复 merge 抢锁 | 最终 `good=360`（**零丢失**）、`bad=0`、`spill_pending=0` |
| 坏行修复杂例 | `kept=2/dropped=2`，坏行留档 |
| 非 UTF-8 垃圾字节遍历 | 好行照常产出，坏行回调收到行号 |

## 7. 缺口（未做，不许含糊）

1. **工具轨迹只覆盖模型调用**：代码任务的"落盘文件、跑测试、审核结论"还没进 trace，
   所以 `mode=code` 的任务轨迹是不完整的；
2. **case 只有 1 条**，而且是探针自洽样本；要形成回归能力，得给真实任务补 20+ 条 case；
3. **没有基线**：`--baseline` 还没跑过第一次，回归检测链路未验证；
4. **用户模拟**（Kaggle 日课提到的长期方向）未做，真实对话仍是动态输入。
