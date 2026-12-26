# 本地托底 v2：短板修补与护栏（2026-12-26）

> 承接 `dsh_local_fallback.md`。这一篇只写「上一版缺什么、v2 怎么补、还差什么」，不重复安装步骤。

## 1. 上一版 5 条短板的真实状态

| 短板 | 状态 | 落点 |
|---|---|---|
| 1.5B 不支持 function calling | **已修** | 不依赖 llama 模板，改用**提示词协议 + 输出解析**：`_tool_protocol()` 把 OpenAI function 定义压成提示，`_extract_tool_call()` 先整体 JSON、再退化为括号配对扫描。实测直连返回 `finish=tool_calls`；经网关流式也透传（`delta.tool_calls`）|
| `auto` 无总预算 | **已修** | `router.auto_deadline_s=90` / `auto_reserve_s=30` / `tail_backends`：兜底通道排在最后、**预留时间**，云端「慢而不挂」不会再吃光预算。实测黑洞地址被 5s 掐掉后本地照常出声 |
| patch 层手改无生成器 | **已修** | `tools/gen_dsh_patch.py --check/--apply`：只替换 models 里的 `local-qwen` 块与 `agent-default-model.model`，其余注释原样保留；写前备份、写后自检幂等 |
| 生成跑飞把服务拖死 | **已修** | 服务端 `_generate()` 一律 `stream=True` 迭代 + `GEN_DEADLINE_S=90s` 硬超时 + `MAX_OUT_TOKENS=512`；`/health` 暴露 `inflight_s`，看守按 `STUCK_INFLIGHT_S=150` 判卡死 |
| 并发单实例 | 未变（设计如此） | 单进程串行，多人用会排队；托底场景可接受 |

## 2. v2 新增的五条护栏（都是这次踩坑换来的）

1. **分档模型**：内存 ≥1700MB 用 1.5B，≥900MB 用 0.5B（`qwen2.5-0.5b-instruct-q4_k_m`，468MB），两档都不够就**明说内存不足、不去抢**——旧版在 1.1GB 可用内存下反复加载 1GB 模型，直接雪崩出 12 个 45MB 僵死进程，机器可用内存跌到 0.8GB。
2. **内存前置闸门**：`serve_local_llm.py --min-free-mb` 在加载前自查，不够就 `exit 3`，把「抢内存」这一步掐在源头。
3. **连续失败退避**：连续 3 次「拉起来但 COLD_LOAD_WAIT 内没就绪」→ 退避 10 分钟再试，不再每 2 分钟往死锁机器里再塞一个进程。
4. **清场严格匹配**：`python.exe` **和** `pythonw.exe` 都匹配（旧版只匹配前者，漏杀 pythonw 起的真服务，导致「杀完仍健康」的假自愈）。
5. **端口可换**：默认 8090（8081 曾被一个不可杀的僵死进程占住），`--port` 或 `AMIKA_LOCAL_PORT` 覆盖，网关 `local-qwen.base_url` 同步到 8090。

## 3. 已知未解（诚实记录）

* **僵死进程杀不掉**：带原生 tools 跑飞过的 `pythonw` 实例会卡在驱动层，`taskkill /F`、`Stop-Process -Force`、WMI `Terminate` 全部返回「没有这个实例」，但 `netstat` 仍显示它 LISTEN 端口、内存仍被占。**只能重启机器清掉**。这类进程存在时，新实例的加载会被页文件拖到 4 分钟以上仍不就绪。
* 因此**托底链的顺序是**：云端（copilot/deepseek/glm/kimi）→ `local-qwen`（llama.cpp）→ `amika-super`（自研 NumPy 主核）。前两级都不可用时，`amika-super` 是**不依赖 llama.cpp、不依赖 GGUF** 的最后一道。
* 代码本体（`tools/serve_local_llm.py`、`tools/local_llm_watchdog.py`、`tools/local_llm_status.py`、`tools/gen_dsh_patch.py`、`patches/auto-budget-and-stream-tool-calls.patch`）已在本机提交 `099d66e`，走 GitHub 连接器的整文件上传排下一批。
