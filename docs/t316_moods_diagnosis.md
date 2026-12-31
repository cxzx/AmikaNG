# T316 诊断｜表达状态机（amika_ng/interaction/moods.py）

- 负责人：青岚（设计负责人）
- 日期：2027-01-01（T316 第 4 轮，自动裁决降级为诊断方案）
- 结论级别：根因部分为已实测证据（驳回记录原文）；修复效果为方案推断，未验证·待执行

## 一、目标复述

落点 `amika_ng/interaction/moods.py`（龙女助手线）。平静(calm)/好奇(curious)/开心(happy)/困惑(confused)/关心(caring) 五态 + 转移条件；纯函数、无外部依赖；给定事件序列输出确定情绪轨迹；`pytest tests/test_moods.py` 全过，含至少 10 条转移用例。

## 二、根因（按轮次）

### 根因 1（最后一轮，直接驳回原因）：测试文件占位符污染

- 证据（墨岩驳回原文，来自任务回执）：「REJECT tests/test_moods.py 中存在多处非法 Python 函数定义 `def [凭据]()`，会导致语法错误且无法执行测试；无越权写入迹象。」
- 判定：`def [凭据]()` 不是合法 Python 标识符，`py_compile` 必然失败，调度器整批回滚。这是生成产物被占位符模板污染，不是状态机逻辑问题。

### 根因 2（前两轮）：实现与测试对「衰减时机」的语义差一拍

- 第 1 轮驳回：`test_deterministic_trajectory` 第 5 位期望 `('caring',0)` 实得 `('calm',0)`（见本人 2027-01-01 00:33:21 交付记录）。
- 第 2 轮驳回：index 3 期望 `('curious',1)` 实得 `('caring',0)`，且轨迹多出一位尾部 `('calm',0)`（见 2027-01-01 00:34:42 交付记录）。
- 判定：两轮都是「强度衰减到 0 后何时回落 calm」的节奏不一致，属语义口径问题，非代码健壮性问题。

## 三、定死的语义口径（唯一规则，实现与测试共用同一张推演表）

1. 事件为 dict：`{"type": <五态之一的事件类型>, "intensity": 1~3}`，intensity 缺省 1。
2. 处理每个事件：先衰减旧状态（强度 >1 则减 1；强度 =1 回落 `('calm',0)`），再施加事件（同情绪强度累加、封顶 3；异情绪切换为事件情绪及其强度）。
3. 轨迹长度 = 事件数，每个事件输出一位，不输出事件间中间态，无尾部衰减项。
4. 空序列 → 空轨迹；`current_mood([])` → `('calm',0)`。
5. 未知事件类型：`_apply` 返回衰减后状态（含 `('calm',0)` 进轨迹）。此为已声明设计点，产品口径如需「未知事件完全静默」须另行定口径，不在本任务范围。

## 四、最小修复方案

只动 2 个文件（≤3 达标），行数预估约 90（≤400 达标）：

1. `amika_ng/interaction/moods.py`：按第三节口径实现 `simulate(events)` 与 `current_mood(events)`，模块级显式转移表，纯函数、零第三方依赖。
2. `tests/test_moods.py`：整体重写，全部使用合法 Python 标识符（禁止任何 `[...]` 占位符形式的函数名）；覆盖 ≥12 条转移断言：
   - 空序列 → 空轨迹；
   - 同情绪累加封顶 3；
   - 异情绪切换；
   - 强度 >1 逐位衰减；
   - 强度 =1 的回落节奏（`('x',1)` 之后下一位仍可为 `('x',0)` 或按口径回落，以推演表为准）；
   - 确定性：同事件序列两次 `simulate` 结果一致。

### 验收用测试骨架（方案附录，评审通过后按此落盘）

以下为方案内嵌片段（本次不改源码，仅评审依据）：

    # tests/test_moods.py 骨架（合法标识符示例）
    def test_empty_events_yield_empty_trajectory():
        assert simulate([]) == []

    def test_same_mood_intensity_caps_at_three():
        events = [{"type": "question", "intensity": 2}, {"type": "question", "intensity": 3}]
        traj = simulate(events)
        assert traj[-1][0] == "curious"

    def test_deterministic_trajectory():
        events = [{"type": "question"}, {"type": "praise"}, {"type": "misunderstand"}]
        assert simulate(events) == simulate(events)

其余用例（≥10 条转移断言）按第三节口径逐条手推后写入，实现与测试共用同一张轨迹表，杜绝心算错位。

## 五、验证步骤（评审通过后执行）

1. 落盘上述 2 个文件。
2. 运行：`C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_moods.py -q`
3. 通过标准：0 failed；用例数 ≥10；`py_compile` 对两文件均通过（调度器自动校验）。
4. 复核：`[[read:tests/test_moods.py]]` 逐函数名检查无占位符残留。

## 六、风险

- 语义口径（第三节第 2、5 条）是我方声明的设计决策，若产品侧要求不同（如未知事件静默、轨迹含中间态），需重新对齐后再改，改动量小（转移表 + 一处循环）。
- 本轮未改源码，`moods.py` 当前仓库态未验证·待执行（本轮为纯推理单轮，未读取当前文件内容，标注待核实）。

## 七、下一步

评审通过本方案后，按第四节一次落盘 2 个文件并跑第五节命令验收；不需要其他同事配合。
