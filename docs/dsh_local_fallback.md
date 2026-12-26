# DSH 本地模型托底：把「云端全挂就断线」补成「云端 → 本地 → 自研核」

> 面向：DSH 使用者 / 青龙研发组运维
> 结论先行：DSH 现在的默认模型改成 `auto`，按序尝试 **云端 → 本地 Qwen1.5B（本机 CPU）→ 自研核**。
> 云端任何一条挂了都不再是「彻底没模型」，最差也有本地小模型能出词 —— 但**它的质量弱于云端，只保证不断线**。

## 1. 先给短板清单（为什么非改不可）

2026-12-26 当天实测：DeepSeek 网页通道返回 `HTTP 503`，而 DSH 的 `agent-default-model` 正是
`deepseek-web-reasoner`：

```
13:39:48 call_abort {'model': 'deepseek-web-chat', 'error': 'HTTP 503: ...'}
```

| # | 短板 | 后果 | 本轮 |
| --- | --- | --- | --- |
| 1 | 默认模型绑死网页通道（易被踢/503） | 通道一挂，DSH 直接不可用 | 已改 `auto` |
| 2 | 模型菜单里没有真本地语言模型 | 断网/云端全挂时无路可走 | 已加 `local-qwen` |
| 3 | 无自动降级 | 报错给用户，不会自己换路 | 已修（网关 `auto` 顺序） |
| 4 | 本地服务无自启、无守护 | 重启电脑就没了 | 已修（vbs + 守护循环） |
| 5 | 没有健康可视化 | 不知道自己在用哪条通道 | 已修（`status.py`） |
| 6 | GPU 加速在这台机器上崩 | 只能 CPU 跑，速度受限 | 已定性（见 §4） |
| 7 | 配置靠手改、多个 `.bak` 堆积 | 重装/换机难复现 | **未修**，进 TODO |
| 8 | 本地模型不支持工具调用 | 本地模式下 agent 只能聊天 | **未修**，进 TODO |
| 9 | 单实例串行推理 | 并发请求排队 | 已知限制 |

## 2. 落地结构

```
DSH NEXT
  └─ provider「Amika 龙女大脑」baseURL=http://127.0.0.1:5800/v1
       ├─ auto            云端按序 → local-qwen → amika-super-1
       ├─ local-qwen      ← 新增（本地托底）
       └─ 其余云端模型      copilot / deepseek-web-* / glm / kimi / deepseekmc
                                   │
Amika 网关 (5800)  ── openai provider ──► 本地服务 (8081) serve_local_llm.py
                                              └─ llama_cpp + qwen2.5-1.5b-instruct-q4_k_m.gguf（CPU）
```

为什么本地服务是**独立进程**而不是塞进 `amika_ng`：项目架构审计禁止主核引入外部 ML 框架
（`scripts/audit_architecture.py` 会报违规）。把它做成 OpenAI 兼容的外部进程，
网关只按 HTTP 调用，既拿到能力又不破坏「主核纯 NumPy 自研」的边界。

## 3. 三个改动点（都可重跑）

1. **本地服务**：`AmikaTest/local_model/serve_local_llm.py`（纯标准库 `http.server` + llama_cpp）
   - `GET /health`、`GET /v1/models`、`POST /v1/chat/completions`（支持 `stream=true` 走 SSE）
   - 进程内单锁串行推理，并发排队而不是崩
   - 不把 prompt 正文写日志（只记 tokens/耗时）

2. **网关**：`runtime/amika_cp/config.json` 增加 provider，并把 `amika_super` 挪到列表末尾，
   使 `model=auto` 的语义变成「云端 → 本地 → 自研核」：

   ```json
   {"name": "local-qwen", "type": "openai", "base_url": "http://127.0.0.1:8081/v1",
    "model": "local-qwen", "model_map": {"local-qwen": "qwen2.5-1.5b-instruct"},
    "api_key": "local", "enabled": true, "timeout_s": 180}
   ```

   ⚠️ 踩过的坑：`model` 必须写成**对外 id**（`local-qwen`），真实上游名放 `model_map`。
   否则 `/v1/models` 里显示的是 `qwen2.5-1.5b-instruct`，DSH 菜单按 `local-qwen` 找会找不到。

3. **DSH**：`~/.dsh/profiles/desktop/cordis.patch.yml`
   - 模型清单增加 `local-qwen`（「本地 Qwen 1.5B（离线托底 · CPU）」）
   - `agent-default-model` 从 `deepseek-web-reasoner` 改为 `auto`

4. **自启与状态**：
   - `local_model/run_local_llm_loop.cmd`：崩溃 5 秒后自动重启
   - `local_model/start_local_llm.vbs` → 已复制到启动文件夹 `AmikaLocalLLM.vbs`
   - `python local_model/status.py`：一条命令看「网关 / 本地模型 / 是否含 local-qwen / 结论」

## 4. 实测（2026-12-26）

| 检查项 | 结果 |
| --- | --- |
| 本地服务健康 | `{"ok": true, "model": "qwen2.5-1.5b-instruct", "load_ms": 2062, "calls": 3}` |
| 直连本地 8081 | 984ms 出词，`usage prompt=39 completion=5` |
| 经网关 5800 调 `local-qwen` | 1713ms，`model=qwen2.5-1.5b-instruct`（映射生效） |
| `/v1/models` | 20 个模型，含 `local-qwen` |
| `status.py` 结论 | 托底链完整：云端全挂也能用本地 Qwen 出词 |

**GPU 那条路走不通，原因是实测崩溃，不是配置没开**：

```
n_gpu_layers=-1（Vulkan，GTX 1050 3GB）
→ OSError: [WinError -529697949] Windows Error 0xe06d7363（MSVC C++ 异常）
→ 同模型 n_gpu_layers=0（CPU）正常，加载 2.0s、出词正常
```

所以托底固定用 CPU。3GB 显存 + 老 Vulkan 驱动在这块卡上不稳，换成更小的模型或修驱动是后续事，
现在**不拿稳定性换速度**。

## 5. 仍然缺的（不许含糊）

1. **本地模型不支持工具调用**：DSH 的 agent 能力（读写文件、跑命令）依赖 function calling，
   1.5B 这档不支持，所以本地模式下只能对话，agent 任务会退化 —— 这是「不断线」而非「等价替换」；
2. **质量差距大**：1.5B 会把身份说错（实测自称「阿里云的大模型」），不能对外当龙女人格用；
3. **配置无生成脚本**：`cordis.patch.yml` 仍是手改 + 备份文件堆积，重装电脑要人工照抄；
4. **`auto` 没有超时预算控制**：云端若「慢而不挂」，用户会等到每条的 timeout 才降级，
   需要给 auto 加总预算（例如 45s 内没出词就跳下一条）；
5. **并发**：单实例串行，多人同时用会排队。

## 6. 日常怎么用

- 正常情况：DSH 里什么都不用改，`auto` 会先走云端；
- 云端全挂时：DSH 模型菜单手动选「本地 Qwen 1.5B（离线托底 · CPU）」直接走本地；
- 怀疑降级了不知道在哪：`python C:\Users\Terry\DoubaoWork\AmikaTest\local_model\status.py`。
## 7. v2 修补（2026-12-26：把「意外时兜不住」的四条路都堵上）

上一节列的 5 条短板，v2 之后的真实状态：

| 短板 | 状态 | 落点 |
|---|---|---|
| 1.5B 不支持 function calling | **已修** | 不依赖 llama 模板，改用**提示词协议 + 输出解析**：`_tool_protocol()` 把 OpenAI function 定义压成提示，`_extract_tool_call()` 先整体 JSON、再退化为括号配对扫描。实测直连返回 `finish=tool_calls`；经网关流式也透传（`delta.tool_calls`）|
| `auto` 无总预算 | **已修** | `router.auto_deadline_s=90` / `auto_reserve_s=30` / `tail_backends`：兜底通道排在最后、**预留时间**，云端「慢而不挂」不会再吃光预算。实测黑洞地址被 5s 掐掉后本地照常出声 |
| patch 层手改无生成器 | **已修** | `tools/gen_dsh_patch.py --check/--apply`：只替换 models 里的 `local-qwen` 块与 `agent-default-model.model`，其余注释原样保留；写前备份、写后自检幂等 |
| 生成跑飞把服务拖死 | **已修** | 服务端 `_generate()` 一律 `stream=True` 迭代 + `GEN_DEADLINE_S=90s` 硬超时 + `MAX_OUT_TOKENS=512`；`/health` 暴露 `inflight_s`，看守按 `STUCK_INFLIGHT_S=150` 判卡死 |
| 并发单实例 | 未变（设计如此） | 单进程串行，多人用会排队；托底场景可接受 |

v2 新增的**稳定性护栏**（都是这次踩坑换来的）：

1. **分档模型**：内存 ≥1700MB 用 1.5B，≥900MB 用 0.5B（`qwen2.5-0.5b-instruct-q4_k_m`，468MB），
   两档都不够就**明说内存不足、不去抢**——旧版在 1.1GB 可用内存下反复加载 1GB 模型，
   直接雪崩出 12 个 45MB 僵死进程，机器可用内存跌到 0.8GB。
2. **内存前置闸门**：`serve_local_llm.py --min-free-mb` 在加载前自查，不够就 `exit 3`，
   把「抢内存」这一步掐在源头。
3. **连续失败退避**：连续 3 次「拉起来但 COLD_LOAD_WAIT 内没就绪」→ 退避 10 分钟再试，
   不再每 2 分钟往死锁机器里再塞一个进程。
4. **清场严格匹配**：`python.exe` **和** `pythonw.exe` 都匹配（旧版只匹配前者，
   漏杀 pythonw 起的真服务，导致「杀完仍健康」的假自愈）。
5. **端口可换**：默认 8090（8081 曾被一个不可杀的僵死进程占住），
   `--port` 或 `AMIKA_LOCAL_PORT` 覆盖，网关 `local-qwen.base_url` 同步到 8090。

### 已知未解（诚实记录）

* **僵死进程杀不掉**：带原生 tools 跑飞过的 `pythonw` 实例会卡在驱动层，
  `taskkill /F`、`Stop-Process -Force`、WMI `Terminate` 全部返回「没有这个实例」，
  但 `netstat` 仍显示它 LISTEN 端口、内存仍被占。**只能重启机器清掉**。
  这类进程存在时，新实例的加载会被页文件拖到 4 分钟以上仍不就绪。
* 因此**托底链的顺序是**：云端（copilot/deepseek/glm/kimi）→ `local-qwen`（llama.cpp）→ `amika-super`（自研 NumPy 主核）。
  前两级都不可用时，`amika-super` 是**不依赖 llama.cpp、不依赖 GGUF** 的最后一道。
