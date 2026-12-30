# T294 Name-that-LLM 基线与对照实验诊断

## 结论

本轮只交付诊断方案，不修改源码。

上轮代码落地连续被驳回。已确认的直接阻断原因是两个独立问题：

1. 基线脚本在测试快照中含无效占位符函数名，不能形成可收集的 pytest 用例。
2. 新增脚本的 diff 在 `self_test` 后未完成 CLI 入口与参数定义，不能满足语法或 pytest 验收。

因此，当前不能据已有资料宣称“复杂特征优于 unigram 基线”或宣称其劣势。两者的结论都仍需固定验证集上的真实运行结果。

## 根因证据

| 项目 | 证据 |
|---|---|
| 任务降级依据 | 当前任务要求明确：连续 3 次代码落地未通过，自动降级为诊断方案；交付仅限 `docs/` 下文档，不改源码。 |
| 上次驳回原因 | 上次真实驳回记录指出：测试快照含无效占位符函数名；新增脚本 diff 在 `self_test` 后未完整定义 CLI 入口与参数。 |
| 已知语法根因（过往快照） | `name_that_llm_baseline.py:83` 曾出现 `SyntaxError: f-string expression part cannot include a backslash`，原因是反斜杠直接出现在 f-string 表达式中。该处应在修复后由真实编译和测试复核，不以旧结论替代本轮结果。 |
| 缺失的运行证据 | 未找到本轮真实验证集输出、CSV、日志或 pytest 通过记录；这些产物在本轮诊断中均标记为待核实。 |
| 环境核验 | 执行仓库定位命令时，Shell 返回 `Permission denied because no interactive user response was available`；因此无法把本机仓库状态、当前文件行号和测试日志补充为新的证据。 |

证据路径：

- 任务快照：`prompt-22632-1798664284082.txt`
- 目标脚本：`experiments/name_that_llm_baseline.py`（待核实：当前拆分仓中的文件状态）
- 目标测试：`tests/test_name_that_llm_baseline.py`（待核实：当前拆分仓中的文件状态）
- 主库：`D:\AmikaNG`
- 工作仓候选：`D:\AmikaRepos\AmikaCore`、`D:\AmikaRepos\AmikaQinglong`、`D:\AmikaRepos\AmikaTeam`、`D:\AmikaRepos\AmikaAssistant`、`D:\AmikaRepos\AmikaDSH`

## 最小修复方案

修复应以“先恢复可运行、再增加实验”为顺序，不做多余重构。

### 1. 消除占位符测试

测试文件只保留可收集、可真实调用目标的 pytest 函数，不得保留空实现、占位符函数名或只检查常量的用例。

最小检查项：

```python
def test_main_help():
    # 调用真实 CLI help 或 main() 分支，
    # 验证 argparse 参数已定义且不抛出异常。
    pass


def test_fixed_validation_split_is_deterministic():
    # 输入同一份规范化提示词，重复运行应得到同一训练/验证切分。
    pass
