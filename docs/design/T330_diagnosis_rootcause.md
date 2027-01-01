# T330 互动事件协议与 schema 测试：根因分析与最小修复方案

## 1. 结论

本轮按自动裁决只交付诊断文档，不修改 `amika_ng/interaction/events.py`、`tests/test_interaction_events.py` 或其他源码。

当前能够确认的直接失败事实是：**代码落地连续 3 次未通过，且既有执行记录显示 pytest 进程在 600 秒内未退出，被调度器以超时终止**（依据：任务说明「本题代码落地连续 3 次没通过」及停云长期记忆 `2027-01-02 01:16:41 · T330-r1` 对调度器输出的摘录）。

600 秒超时本身不能证明具体阻塞点。它可能发生在模块导入、pytest 用例收集、单个测试执行、JSON 编解码或时序校验中的某一处。**卡死的具体函数与代码行目前未定位，标为待核实，不在本方案中臆造。**

最小修复策略是先把「600 秒无反馈」改为「带逐用例进度与崩溃/超时堆栈的有界运行」，取得真实失败现场；随后只针对现场指向的阻塞点做局部修复。不得用 `skip`、删除时序断言、放宽 `MID_PHONEME_EMOTION` 校验或缩小 schema 拒绝范围来换取测试退出。

## 2. 证据与事实边界

| 类型 | 内容 | 出处与可信边界 |
|---|---|---|
| 已确认任务事实 | 代码落地连续 3 次未通过；本轮降级为只交 `docs/` 下诊断文档 | 当前任务 L1「自动裁决」段 |
| 已有执行记录摘录 | 调度器使用 `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest` 运行测试，600 秒内未退出 | 停云长期记忆 `2027-01-02 01:16:41 · T330-r1`；该记录是历史执行摘录，本轮未重新执行 |
| 已贴源码事实 | `events.py` 定义 `PROTOCOL_VERSION = "1.0"`、`EVENT_TYPES` 四类、`EMOTION_STATES` 五态、`EPSILON = 1e-6`、`_PAYLOAD_FIELDS` 和 `EventValidationError(ValueError)` | L2 所贴 `amika_ng/interaction/events.py` 首部快照 |
| 已贴协议事实 | 公开接口为 `validate_event`、`validate_events`、`encode_events`、`decode_events`、`example_events`；`InteractionProtocolError` 是 `EventValidationError` 兼容别名；拒绝重复 JSON 键、`NaN`、`Infinity` | L2 所贴 `docs/design/interaction_events.md` 首部快照 |
| 已贴测试事实 | 首个测试调用 `example_events()`、`encode_events`、`decode_events`，并断言 `InteractionProtocolError is EventValidationError`、`EVENT_TYPES == {"text_token", "emotion", "viseme", "action"}`；随后按四种类型参数化调用 `validate_event` | L2 所贴 `tests/test_interaction_events.py` 首部快照 |
| 未核实内容 | `events.py` 中部及后半实现、协议文档后半、测试文件首个测试之后的全部用例、`amika_ng/interaction/__init__.py` 当前导出内容 | L2 快照被截断；本方案不把这些部分写成已读事实 |
| 未核实运行结果 | 当前工作区三个落点文件是否仍为上述快照版本；当前 pytest 是否仍超时、超时位置在哪 | 本轮按纯模型推理约束未执行 shell/pytest；下方命令为待执行验证步骤 |

### 已知口径与风险点对照

- 协议要求：未知 payload 字段、未知事件类型、未知顶层字段和不支持版本抛 `EventValidationError`，不得泄漏 `KeyError` 或 `TypeError`（团队事实库口径）。
- 时序要求：存在 viseme 时，首事件 `t_start=0`，相邻口型按顺序无缝衔接，容差 `1e-6`；emotion 的 `t_start` 必须落在口型起点或终点，否则报 `MID_PHONEME_EMOTION`（团队事实库口径）。
- 测试首行快照还验证了别名异常类身份与 JSON 往返；因此最小修复不能只改 schema 校验而忽略 `encode_events`/`decode_events` 往返和 `__init__.py` 导出。
- 早期失败记录曾出现 `ImportError`：调用方从 `amika_ng.interaction` 导入 `EVENT_TYPES`，而包入口未导出（停云长期记忆 `T330-r1` 前一轮记录）。该问题与本轮「600 秒超时」是两类不同症状，不能互相替代为根因。

## 3. 根因假设（按优先级排列，均需可证伪）

在取得逐用例进度前，以下均为**假设，不是已证实根因**。

### H1：某条测试触发了不终止的循环或递归

- 可能位置：`validate_events` 的序列/时序扫描、`decode_events` 的流式或逐对象解析、示例流构造 `example_events`。
- 为什么怀疑：这些路径位于已贴测试的首批调用链上；若内部 `while` 游标不前进或递归缺少终止条件，pytest 会表现为长时间不退出，而不是立即失败。
- 可证伪预测：用 pytest 的 `-vv -s` 逐用例输出运行；若超时前最后打印的用例固定是同一个，且 `faulthandler` 在超时点反复显示同一个 `events.py` 循环/递归栈帧，则 H1 成立。若堆栈位于解释器导入锁或第三方导入，则 H1 不成立。

### H2：阻塞发生在模块导入或测试收集阶段，而非某条断言

- 可能位置：`amika_ng/__init__.py`、`amika_ng/interaction/__init__.py` 的重型导入或初始化副作用；或测试模块顶层代码。
- 为什么怀疑：已贴测试在模块顶层直接导入 `amika_ng.interaction.events`；若包入口连带初始化网络、设备或线程资源，pytest 可能在打印任何用例前卡住。
- 可证伪预测：`python -c "import amika_ng.interaction.events; print('IMPORT_OK')"` 在独立有界子进程中也超时，或堆栈停在 import 机制/包初始化代码，则 H2 成立；若导入立即打印 `IMPORT_OK` 而收集阶段仍卡住，则改查收集期执行路径。

### H3：测试并非死循环，而是单用例数量或输入规模放大导致运行时间超过阈值

- 可能位置：参数化用例展开、深拷贝或大 JSON 输入往返。
- 可证伪预测：`pytest --collect-only -q` 能在有界时间内完成，且 `-vv` 显示持续有用例完成、只是总时长超过限制。若长时间没有任何新用例完成且堆栈固定，则 H3 不成立。
- 注意：即使 H3 成立，也只能优化实现或不必要的测试重复输入；按任务验收，不能削减协议行为覆盖来「提速」。

### H4：超时是表象，真实问题是校验不收敛前的反复异常/重试或外部资源等待

- 可证伪预测：进程 CPU 时间接近零、线程转储显示阻塞在锁/IO/事件等待，而非 Python 计算帧。若堆栈全部是纯 Python 计算帧，则转向 H1。

## 4. 最小修复方案

### 第一步：只取证，不改协议行为

1. 固定使用团队指定解释器 `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe`，避免沙箱 Python 3.13 缺 pytest 造成假失败。
2. 先做有界导入探针，区分「导入卡住」与「测试运行卡住」。
3. 再跑 `pytest --collect-only -q`，区分「收集卡住」与「执行卡住」。
4. 最后跑 `pytest -vv -s` 并用外层子进程超时杀死整棵进程树，同时开启 `faulthandler` 定时转储，确保拿到最后开始的用例名和 Python 栈，而不是只得到一句 timeout。
5. 若确认是具体用例，单跑该用例并加 `-x`；重复运行至少 3 次确认不是偶发环境阻塞（3 次为复现确认方案次数，非已完成实测）。

### 第二步：按现场只改一个阻塞点

- 若 H1（游标/递归不终止）：在 `events.py` 对应解析或校验循环中保证每次迭代游标严格前进、递归深度由输入长度有限约束；对重复 JSON 键拒绝使用 `json.loads(..., object_pairs_hook=...)` 的一次性扫描，避免二次解析嵌套结构；时序检查改为对序列做单次有界遍历。保留全部输入拒绝规则。
- 若 H2（包入口副作用）：把 `amika_ng/interaction/__init__.py` 收敛为轻量显式导出（如 `EVENT_TYPES`、`EventValidationError`、`InteractionProtocolError`、`validate_event`、`validate_events`、`encode_events`、`decode_events`、`example_events`），不在包导入时执行网络、线程、音频设备或模型初始化。此处具体文件现状待核实，修改前先读该文件。
- 若 H3（非病态的规模放大）：先用性能剖析（`cProfile`）定位热点；优先消除 `validate_event` 与 `validate_events` 间的重复深拷贝或重复序列扫描，不改公开返回值、不修改调用方输入、不放宽 `seq` 连续性或时间容差。
- 若 H4（锁/IO 等待）：把协议层保持为纯内存、纯函数计算；任何外部初始化从事件校验路径剥离。协议校验本身不应访问网络、磁盘锁或音频设备。

### 第三步：补齐最小针对性测试（仅在诊断完成后恢复代码任务时做）

保留现有公开行为测试，并针对根因补一条「会卡住或会失败于旧实现、修复后快速通过」的回归测试，例如：

- 若是游标不前进：构造会触发该分支的合法/非法序列，断言在本地函数调用内直接返回或抛 `EventValidationError`（测试本身不依赖 sleep 判死）。
- 若是导入副作用：在干净子进程中导入 `amika_ng.interaction` 与 `amika_ng.interaction.events`，断言退出码为 0 且所需符号可导入。
- 协议回归继续覆盖：
  - 示例流 `decode_events(encode_events(example_events())) == example_events()`，且原输入未被修改；
  - 非首 viseme `t_start` 不等于前一段 `t_end`（容差 `1e-6` 之外）、首 viseme `t_start != 0` 显式拒绝；
  - emotion `t_start` 落在口型内部而非边界时抛 `EventValidationError` 且 `.code == "MID_PHONEME_EMOTION"`；
  - 未知事件类型、未知 payload 字段、错误 `version`、布尔值 `seq` 均抛 `EventValidationError`，不泄漏 `KeyError`/`TypeError`；
  - JSON 重复键、`NaN`、`Infinity` 显式拒绝。

## 5. 验证步骤与可复现命令

以下命令**本轮未执行，输出待实测**。工作目录为 `D:\AmikaNG`。

### 5.1 导入与收集有界探针

PowerShell 有界运行方式（60 秒为诊断阈值，超时后打印进程树已终止并返回非零）：

```powershell
$py = 'C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'
$p = Start-Process -FilePath $py -ArgumentList '-X','faulthandler','-c','import amika_ng.interaction.events as m; print("IMPORT_OK", sorted(m.EVENT_TYPES))' -PassThru -NoNewWindow -RedirectStandardOutput import_probe.out -RedirectStandardError import_probe.err
if (-not $p.WaitForExit(60000)) {
    taskkill /PID $p.Id /T /F | Out-Null
    Write-Output 'IMPORT_PROBE_TIMEOUT_60S'
} else {
    Write-Output "IMPORT_PROBE_EXIT=$($p.ExitCode)"
    Get-Content import_probe.out
    Get-Content import_probe.err
}
