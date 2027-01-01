# T330 互动事件协议与 schema 测试超时诊断及最小修复方案

## 1. 结论

- 上次交付未通过的直接原因已经明确：测试进程在 600 秒内没有退出，被调度器以超时终止，因而没有取得 pytest 的通过/失败结果。
- 当前证据只能证明“测试进程超时”，不能证明具体卡在导入、用例收集、某一条用例还是某次协议校验。卡死的代码行属于**未定位（待核实）**，本方案不臆测行号或循环位置。
- 本轮按自动裁决只交付诊断文档，不修改 `events.py`、`test_interaction_events.py` 或其他源码。
- 最小修复方向：先用有界子进程和 `faulthandler` 把 600 秒无反馈缩短为 20～60 秒可定位现场，再按堆栈处理唯一阻塞点；协议校验保持纯内存、有限遍历，测试保留全部既有行为断言，不用 `skip`、放宽断言或缩小断言范围掩盖超时。

## 2. 证据与事实边界

| 类型 | 内容 | 出处 |
|---|---|---|
| 已确认的失败事实 | 调度器执行 `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest D:\AmikaNG\tests\test_interaction_events.py -q`，在 600 秒后报 `timed out after 600 seconds` | 本任务 L1「上次没通过的真实原因」原文 |
| 已确认的落点 | `amika_ng/interaction/events.py`、`docs/design/interaction_events.md`、`tests/test_interaction_events.py` | 任务 L1 与 L2 快照路径 |
| 已确认的公开接口 | `events.py` 快照可见 `PROTOCOL_VERSION="1.0"`、`EVENT_TYPES`、`EMOTION_STATES`、`EventValidationError` 等；文档快照列出 `validate_event`、`validate_events`、`encode_events`、`decode_events`、`example_events`，并称 `InteractionProtocolError` 为同一异常类的兼容别名 | L2 中 `events.py` 与 `interaction_events.md` 首部快照 |
| 已确认的测试导入面 | 测试从 `amika_ng.interaction.events` 导入 `EVENT_TYPES`、`EventValidationError`、`InteractionProtocolError`、`decode_events`、`encode_events`、`example_events`、`validate_event`、`validate_events` | L2 中 `tests/test_interaction_events.py` 首部快照 |
| 已确认的协议口径 | 口型首事件 `t_start=0`、相邻口型无缝（容差 `1e-6`）；情绪 `t_start` 必须落在口型起点或终点（含 0），否则报 `MID_PHONEME_EMOTION`；未知事件显式拒绝且不崩溃 | 任务 L1 与团队事实库口径 |
| 未验证项 | `events.py` 后半部分、`interaction_events.md` 后半部分、`test_interaction_events.py` 首个测试之后的全部内容；`amika_ng/interaction/__init__.py`、根 `conftest.py` 与 pytest 插件配置当前内容 | 快照只贴了首部，不能据此推断 |

注意：L2 文档快照中有一处脱敏占位，不能当作真实的 `EMOTION_STATES` 取值依据；实际枚举值以未脱敏的 `events.py` 原文复核为准。本诊断不修改情绪枚举。

## 3. 根因假设（按排查优先级排序，均可证伪）

1. **协议校验或示例生成中存在无进展循环，或错误输入触发了非预期的大/无限遍历。**
   - 可证伪预测：用 `faulthandler` 定时转储后，主线程反复停在 `events.py` 的同一个循环/函数帧；固定该处的遍历边界或推进条件后，最小复现用例在秒级结束。
   - 当前状态：未验证；快照没有贴出 `validate_events` 等函数实现。

2. **超时发生在测试模块导入、用例收集、包初始化或 pytest 插件加载阶段，而不是断言执行阶段。**
   - 可证伪预测：`--collect-only` 在短超时内同样不退出；`faulthandler` 栈落在 import、`__init__.py`、`conftest.py` 或第三方插件入口；禁用项目自定义 `addopts`（仅作对照诊断）后行为改变。
   - 当前状态：未验证。

3. **协议纯函数或 `example_events()` 间接触发了外部 I/O、网络请求、子进程、文件锁或阻塞等待。**
   - 可证伪预测：`faulthandler` 栈停在 socket、HTTP、subprocess、锁等待或文件读取；移除纯函数中的外部副作用后，同一用例快速返回。
   - 当前状态：未验证。协议 schema 校验和示例数据本身按职责应是纯内存操作；若栈证实存在外部依赖，应把外部调用移出纯函数，而不是给测试加跳过标记。

4. **不是死循环，而是单个用例极慢或参数化组合放大导致总耗时超过 600 秒。**
   - 可证伪预测：进程持续输出新的 `PASSED`/用例行（`-vv`），或有进度但最终超过内部时限；`faulthandler` 栈不固定在同一行，总用例数与耗时分布能解释长耗时。
   - 当前状态：未验证。是否属于此类必须由逐用例进度证明，不能凭“测试多”直接认定。

以上任一假设都不支持直接重写整个协议模块。先拿堆栈和卡点用例，再做局部修复。

## 4. 最小诊断步骤（先定位，不改源码）

以下命令均在 `D:\AmikaNG` 下执行。解释器固定使用调度器指定的 Python 3.11。

### 4.1 给收集阶段加 20 秒硬上限，排除收集期卡死

用 `subprocess.run(..., timeout=20)` 包住原解释器，避免依赖系统 `timeout` 命令或第三方 pytest 插件：

~~~powershell
& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" -c "import subprocess,sys; cmd=[sys.executable,'-m','pytest','tests/test_interaction_events.py','--collect-only','-q','-o','addopts=']; r=subprocess.run(cmd,timeout=20); sys.exit(r.returncode)"
~~~

判读：

- 20 秒内返回 exit code 0：收集阶段本身能完成，继续 4.2。`-o addopts=` 只用于隔离配置干扰，不作为最终验收入口。
- 抛出 `subprocess.TimeoutExpired`：超时在收集/导入链路；转到 4.3 获取栈，重点查包导入与插件加载。
- 非零退出且立即结束：记录真实 ImportError/收集错误，先修该显式错误，再处理超时。

### 4.2 跑用例并定期输出栈，锁定卡死用例

`faulthandler.dump_traceback_later` 不依赖 pytest-timeout 包；每 20 秒把当前线程栈打到 stderr，外层 60 秒杀掉整个测试子进程：

~~~powershell
& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" -c "import subprocess,sys; code='import faulthandler,pytest,sys; faulthandler.dump_traceback_later(20,repeat=True); sys.exit(pytest.main(sys.argv[1:]))'; cmd=[sys.executable,'-c',code,'tests/test_interaction_events.py','-vv','-x','-o','addopts=']; r=subprocess.run(cmd,timeout=60); sys.exit(r.returncode)"
~~~

判读：

- `-vv` 最后打印但未结束的用例名，就是第一个最小复现目标。
- 60 秒内 exit code 0：说明超时与 `addopts`、插件配置或特定命令行参数有关，回查 `pyproject.toml`/`pytest.ini`/`setup.cfg` 与 `conftest.py`；本分支原因属于**待核实**。
- 再次超时：保存最后一个用例名和最后一组 Python 栈，进入最小修复，不再盲跑 600 秒。

若需要验证“加回项目 `addopts` 是否改变结果”，去掉 `-o addopts=` 再跑一次同样的 60 秒有界命令即可。

## 5. 最小修复方案（按定位结果只选对应分支）

### 分支 A：栈停在 `events.py` 的循环或递归

- 将序列校验改为对有限序列的单次显式遍历（如按 `enumerate(events)` 检查 `seq == index`），不让循环条件依赖浮点 `t_start` 是否自行变化。
- 在时序计算前先做类型与有限性检查：拒绝布尔值充当数值、拒绝 `NaN`/`Infinity`、非数值时长在抛 `EventValidationError` 前完成判断，避免异常在算术比较里才暴露或进入异常边界计算。
- 口型连续性检查只比较相邻项：`t_start` 与上一项结束时间差不超过 `1e-6`，首项 `t_start=0`。情绪边界检查只对当前情绪时间与已收集的口型端点集合做成员判断；不要把端点集合构造成无界增长对象。
- 保持异常契约：所有协议违例抛 `EventValidationError`（带稳定 `.code`），未知类型/字段显式拒绝，不改成返回 `False`，也不泄漏 `KeyError`/`TypeError`。
- 回归测试必须保留 `MID_PHONEME_EMOTION` 断言，并新增或确认一条针对本次卡死输入的公开接口测试（调用 `validate_event`/`validate_events`/`decode_events`，不调用私有函数）。

### 分支 B：栈停在导入、`__init__.py`、`conftest.py` 或插件

- 把协议模块顶层的外部分析、网络连接、模型加载、子进程启动移出 import 路径；schema 常量与纯校验函数在导入时不访问外部服务。
- 若来自项目自定义 `addopts` 或 `conftest.py` 钩子，只调整导致无关副作用的配置/钩子作用域，使 `tests/test_interaction_events.py` 不初始化无关重服务。
- 不用全局关闭所有 pytest 插件作为最终修复；`-o addopts=` 仅是诊断对照。

### 分支 C：栈停在外部 I/O 或子进程等待

- `example_events()` 改为返回本地构造的确定性数据（每次调用返回新对象，调用方修改不污染后续调用），不在函数内部联网或读取业务运行时状态。
- `validate_event`、`validate_events`、编解码函数只处理传入的事件/字符串/字节，不做网络请求和子进程调用。
- 若某外部行为确有独立需求，应与协议单测分离到明确的外部集成测试；不得删掉 T330 要求的本地协议测试。

### 分支 D：确认只是用例慢，没有死循环

- 用 `-vv --durations=10` 找出耗时前 10 的用例，只优化造成重复全量扫描/重复深拷贝的实现。
- 不通过删除参数化分支、把断言改成恒真或放宽 `1e-6` 时序容差来提速。
- 协议算法正常输入应在有限线性工作内完成；具体优化点以 `--durations` 实测数据为准。

## 6. 防再次无反馈超时

修复源码后，建议给协议测试建立一个**进程外有界回归用例**，专门防止同类死循环再次让整条 pytest 命令挂死：

- 用 `subprocess.run([sys.executable, "-c", child_code], timeout=5)` 在子进程里调用公开 `validate_events`，`child_code` 只放触发本次缺陷的最小输入。
- 断言子进程在 5 秒内退出，且按预期抛 `EventValidationError`（返回码与 stderr 中有该异常名）或正常返回；超时会让测试明确失败，而不是卡死整个 pytest 进程。
- 子进程超时后由 `subprocess.run` 清理；Windows 下无需依赖 Unix signal 或额外 pytest 插件。
- 正常公开行为测试仍在当前进程直接调用公开接口，不为所有普通用例增加子进程开销。

## 7. 验证步骤与验收命令

本轮处于纯模型推理交付模式，**以下命令本轮未执行，所有输出均为“未验证·待执行”**；不得把预期结果写成已实测结果。

1. 快速收集检查（20 秒内部硬上限）：执行 4.1 命令。
   - 预期：exit code 0，收集到非零用例数；具体用例数未验证，以实测输出为准。
2. 全文件有界测试（60 秒内部硬上限，关闭 `addopts` 仅作对照）：
   - 执行 4.2 第二条命令的完整测试版本（不加 `--collect-only`）。
   - 预期：无 `TimeoutExpired`，pytest 汇总为全部通过、exit code 0；未实测。
3. 恢复原始配置口径，执行原验收命令，但外层加 120 秒内部看门狗以便失败时快速留证：

~~~powershell
& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" -c "import subprocess,sys; cmd=[sys.executable,'-m','pytest',r'D:\AmikaNG\tests\test_interaction_events.py','-q']; r=subprocess.run(cmd,timeout=120); sys.exit(r.returncode)"
~~~

   - 预期：exit code 0，无超时；未验证·待执行。
4. 单独核对调度器原命令（不带任何附加参数）：

~~~powershell
& "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" -m pytest D:\AmikaNG\tests\test_interaction_events.py -q
~~~

5. 协议行为必须逐项在测试输出中覆盖并通过：
   - 四种事件 `text_token`、`emotion`、`viseme`、`action` 的合法示例通过校验，编解码往返一致且不修改输入。
   - 非法 schema、未知顶层/payload 字段、未知事件类型、非法版本与非法 JSON 显式抛 `EventValidationError`，不崩溃、不泄漏 `KeyError`/`TypeError`。
   - 口型首事件 `t_start != 0`、相邻重叠或留空（超出 `1e-6` 容差）被拒绝。
   - 情绪 `t_start` 不在任何口型起点/终点（含 0）时抛错，且 `.code == "MID_PHONEME_EMOTION"`。
   - 新加的防卡死子进程回归测试在 5 秒内完成。

证据落盘要求：执行第 3、4 条时把完整 stdout/stderr 与退出码保存到任务执行日志（由调度器/终端重定向生成，例如 `team/logs/T330-pytest-verify.log`），交付评审时引用该真实日志路径；本轮不预写不存在的日志内容。

## 8. 下一步与风险

- 下一步执行顺序：4.1 收集诊断 → 4.2 栈与卡点用例 → 按第 5 节唯一命中的分支改最小范围源码与对应测试 → 第 7 节完整验收。若改源码，另起代码任务并附测试文件，遵守单次改动文件数限制。
- 风险 1：把诊断用的 `-o addopts=` 当成最终通过依据，掩盖项目插件配置问题。规避：第 7 节第 3、4 条必须恢复原配置通过。
- 风险 2：只加外层超时杀掉测试，未修死循环，下一轮换一条输入仍卡死。规避：必须依据 `faulthandler` 栈修触发点，并保留进程外超时回归测试。
- 风险 3：为消除阻塞而吞掉异常或放宽时序/字段校验。规避：未知事件、非法字段和 `MID_PHONEME_EMOTION` 断言全部保留。
- 风险 4：当前源码快照不完整，修复者若按猜测行号改代码会误伤接口。规避：改动前先读取完整 `events.py` 与 `test_interaction_events.py`，以实测栈和公开测试名为准。

## 9. 成文自查（参照任务随附的 Humanizer-zh 要点）

本轮未读取本地完整 `SKILL.md`，仅按任务中给出的规则做去空话与保留确定程度自查：

| 改前写法 | 改后写法 | 差异 |
|---|---|---|
| “测试大概是卡死在某个循环里” | “超时事实已确认；具体卡点未定位，列出 4 个可证伪假设” | 区分已确认事实与未验证推断，不把猜测写成根因 |
| “优化测试代码，加强校验，确保不再超时” | “4.1 收集 20 秒上限；4.2 每 20 秒转储栈、60 秒外层上限；按命中分支改最小位置” | 把空泛动作换成命令、时限与判读条件 |
| “已经验证协议测试全部通过” | “本轮命令未执行，预期结果标未验证·待执行；通过与否以原命令和真实日志为准” | 不编造运行结果，保留验收边界 |
