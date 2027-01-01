# Voice Gender 基线诊断与最小修复方案

维护人：研微

## 结论

本轮只交付诊断方案，不修改源码。

真实 Voice Gender 基线未完成复现：当前可核实的证据只证明基线实现和测试曾连续失败，未找到经核验的真实 `voice.csv`，因此不能把任何准确率或 F1-macro 数值写成已实测。

上一轮被驳回的根因是实现口径与文档口径不一致：

1. 文档要求 sklearn 的分层切分和 `Pipeline`，但实现没有落地该口径。
2. 实现曾在分层时未按标签分层。
3. 未知标签曾静默映射为 `female`，掩盖了越界输入。
4. 实现未完整落地标签别名与归一化、20 列数值校验、缺失值校验以及有限值校验。

上述结论来自本任务的只读证据摘录和审核驳回记录；不是对未提供的源码或数据进行推断。

## 已实测

| 项目 | 证据 | 状态 |
|---|---|---|
| 基线环境曾报缺少 pandas | 前序实测摘录：`tests/test_voicegender_baseline.py` 第 8 行 `import pandas as pd`，报 `ModuleNotFoundError: No module named 'pandas'` | 已实测 |
| 分层切分曾因测试样本不足失败 | 前序实测摘录：`stratified split requires at least 2 rows for label ...` 报错 | 已实测 |
| 审核明确拒绝非 sklearn 实现 | 审核记录：未实现文档规定的 sklearn 分层切分与 Pipeline，切分口径不一致，无法确认通过测试 | 已实测 |
| 数据集实际来源未被定位 | 当前任务证据未提供可验证的真实 `voice.csv` 路径或日志 | 未实测 |
| 数据行数和指标 | 约 3168 行是资料口径，不是当前实测结果；准确率、F1-macro 均未实测 | 未实测 |

## 待核实

| 项目 | 待核实口径 |
|---|---|
| 数据源 | 实际 `voice.csv` 的仓库内路径、来源和校验和 |
| 原始记录数 | CSV 中读入的完整行数 |
| 最终使用数 | 经过标签、列、缺失值和有限值校验后保留的行数 |
| 标签分布 | male/female 计数及是否有未知标签 |
| 最终指标 | 一次真实运行产出的 accuracy 和 F1-macro |
| 模型口径 | sklearn 是否包含标准化与逻辑回归，参数是否与文档一致 |

数据口径约定如下；其中数据行数和指标仍为待核实时期：

| 项目 | 规定口径 |
|---|---|
| 数据集 | Kaggle voicegender |
| 特征数 | 20 个声学特征 |
| 标签 | male、female |
| 随机种子 | 42 |
| 切分 | 使用 sklearn 分层切分，训练集 80%、测试集 20% |
| 预处理与模型 | 使用 sklearn `Pipeline`，包含标准化和逻辑回归 |
| 主要指标 | accuracy、F1-macro |
| 数据记录数 | 原始记录数和最终使用数必须同时记录 |

本表区分资料口径和已实测证据：随机种子、特征数、标签集合和约 3168 行均来自任务资料，未经真实文件核验。

## 根因

根因是三层口径断链：

1. 文档口径未与实现口径绑定。
2. 测试只关注局部异常，没有从真实数据入口、分层切分和最终指标形成端到端证据链。
3. 标签处理和输入校验没有前置为硬失败规则，未知标签和异常数值可能被静默处理。

直接证据：

- `tests/test_voicegender_baseline.py` 曾因缺少 pandas 阻塞收集。
- 分层切分曾因每个标签可用记录不足而抛出 `ValueError`。
- 审核记录明确指出 sklearn 分层切分与 `Pipeline` 未落地。
- 当前证据中没有真实 `voice.csv` 与运行日志，不能证实约 3168 行口径或任何指标。

## 最小修复方案

只允许在后续实现轮次修改文档和必要的脚本、测试；本轮不落地任何源码修改。

```python
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import train_test_split

pipeline = Pipeline([
    ("standardize", StandardScaler()),
    ("classifier", LogisticRegression(random_state=42, max_iter=1000)),
])

train_x, test_x, train_y, test_y = train_test_split(
    features,
    labels,
    test_size=0.20,
    random_state=42,
    stratify=labels,
)
pipeline.fit(train_x, train_y)
