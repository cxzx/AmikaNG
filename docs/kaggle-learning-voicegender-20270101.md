# Voice Gender 基线诊断与最小修复方案

维护人：研微

## 结论

本轮只交付诊断方案，不修改源码。

此前最明确的失败证据是测试收集阶段的 `ModuleNotFoundError`：测试环境未安装 `sklearn`，而实现把依赖放在模块顶层无条件导入，收集测试时即中断。最小修复应保持固定口径不变，只修改实现的依赖导入边界：

1. 保留 `train_test_split(test_size=0.2, stratify=y, random_state=42)`。
2. 保留 `Pipeline(StandardScaler, LogisticRegression)`。
3. 对缺失的 `sklearn`/`numpy` 使用顶层可捕获的依赖导入；缺失依赖时依赖名置为 `None`。
4. 只有在真正调用 `train_and_evaluate` 或其他需要 sklearn 的训练路径时，才抛出明确的运行时依赖错误。
5. `load_csv` 和契约校验不依赖 sklearn，应在当前轻量环境下仍可单测。
6. 若修复依赖导入后仍因错误文案不匹配失败，应只改实现的报错文案以对齐测试，不改测试、不改口径。

## 根因证据

以下结论来自本轮任务快照中的实测记录与历史归档；未作新环境复跑：

- 历史实测摘要记录：测试失败发生在 `tests/test_voicegender_baseline.py` 收集阶段，堆栈指向模块导入产生的 `ModuleNotFoundError`。
- 同一份历史摘要明确指出实现曾在模块顶层无条件导入 sklearn，原因成立所需证据是测试环境缺少 sklearn。
- 固定口径来自任务中的资料约束：随机种子 `42`、分层切分 `test_size=0.2`、标签仅 `male/female`、特征为 `20` 列数值、模型为 `Pipeline(StandardScaler, LogisticRegression)`。

证据等级：静态证据和历史实测摘要为主要依据；本轮没有对当前工作区执行新一轮命令复跑，因此不能宣称当前源码状态、测试状态或指标已经复现。

## 最小修复方案

只允许改动一个实现文件：`experiments/voicegender_baseline.py`。测试文件和口径文档不修改。

依赖处理应满足：

- 模块顶层可成功导入，即使 sklearn 或 numpy 未安装。
- 缺失依赖时不隐藏为静默成功。
- 标签、特征列数、缺失值、非数值、非有限值和行列数不匹配均继续抛出 `ValueError`。
- 训练入口缺失依赖时抛出可判定的 `RuntimeError`，而不是在测试收集阶段抛出 `ModuleNotFoundError`。
- 不使用合成数据伪造真实指标。

不建议在本轮诊断方案之外：

- 不改为手写模型替代 sklearn `Pipeline`。
- 不删除分层切分或随机种子。
- 不把未知标签静默映射成已知标签。
- 不新增与任务无关的文件或依赖。

## 验证步骤

1. 在已装 pytest 与缺少 sklearn 的轻量环境运行：
   `C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe -m pytest tests/test_voicegender_baseline.py -q`
2. 验证测试收集不再因模块顶层导入失败。
3. 验证 `load_csv` 与数据契约测试可运行；无效分支应按测试文案产生 `ValueError`。
4. 验证训练入口在缺少 sklearn 时产生明确的 `RuntimeError`。
5. 在具备 sklearn、numpy 和真实 `voice.csv` 的环境运行完整基线：
   固定切分、固定种子、只允许 `male/female`、只接受 `20` 列数值特征，并记录结果。

## 实测与待核实

| 项目 | 状态 |
|---|---|
| 固定切分资料口径 | 已有资料口径；待对当前实现逐行核验 |
| 模型资料口径 | 已有资料口径；待对当前实现逐行核验 |
| 标签和特征契约 | 已有资料口径；待对当前实现逐行核验 |
| `ModuleNotFoundError` 根因 | 历史实测摘要支持；本轮未新复跑 |
| sklearn 缺失时依赖边界修复 | 最小方案；待实现并跑回归 |
| 真实数据指标约 97% accuracy | 待核实；无真实数据不可实测 |
| 数据约 3168 行、20 个特征 | 待核实；无数据或数据描述来源不可确认 |
| 测试最终通过 | 待核实；本轮未取得新测试输出 |

## 风险与验收口径

- 中风险：真实数据缺失时，指标类测试应跳过；不能用合成数据冒充真实准确率。
- 中风险：把 sklearn 改成延迟导入只能解决收集失败；若测试中的错误文案与实现不一致，仍需逐条核对。
- 高风险：若只根据资料口径宣称约 97% accuracy 已复现，将越过可验证性红线。
- 验收以真实测试输出和真实数据运行为准，而不是静态常量或历史结论。
