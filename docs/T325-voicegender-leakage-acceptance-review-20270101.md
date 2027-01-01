# T325 Voice Gender 切分、近重复与验收复核

**复核人：** 白露
**复核日期：** 2027-01-01
**复核范围：** 评测切分、近重复风险和文档结论，不扩展为训练或实现任务。

## 结论

**验收结论：暂不通过。**

资料未证明基线切分符合文档口径，也未证明评测不存在数据泄漏。

资料要求固定 `seed=42`、分层 8:2 切分、`accuracy` 和 `F1-macro`，并同时记录原始记录数与最终使用数；另有资料称实际实现曾未按标签分层、未知标签静默映射为 female、未落地标签别名归一化、20 列数值与缺失校验，以及指定的 sklearn 切分和 Pipeline。该冲突使“已通过”结论无法成立。

近重复审计状态为未验证：资料中没有重复判定规则、重复组清单、去重前后行数、哈希或相似度阈值，也没有跨训练集、验证集和提交集的成员归属审计。

## 已核验证据

| 项目 | 来源证据 | 核验结论 |
|---|---|---|
| 本轮任务边界 | `prompt-45724-1798792480177.txt` 中 L1 | 唯一目标是复核评测切分、近重复风险和文档结论 |
| 旧验收口径 | 同一文件中的 T321/T323 摘录 | 要求证据可复现、原始行数与最终使用数可对账 |
| 切分口径 | 同一文件中的资料摘录 | 固定 `seed=42`、分层 8:2；未提供真实运行日志 |
| 实现冲突 | 同一文件中的资料摘录 | 曾未按标签分层、未知标签静默映射为 female |
| 数据规模 | 同一文件中的团队事实摘录 | 约 3168 条、20 个声学特征、标签 male/female；均待核验 |
| 文档结论 | 同一文件中的 T321/T323 摘录 | 缺少指标、日志、冻结集版本、近重复审计和目标文档真实文本 |

## 必须满足的验收口径

1. 固定冻结数据版本、文件哈希、记录数、列名和标签值。
2. 固定 `seed=42`，按标签执行分层 8:2 切分。
3. 优先使用可复现的 sklearn 切分口径：
   `train_test_split(..., test_size=0.2, stratify=y, random_state=42)`
4. 未知标签、缺失值、非数值或非有限值必须显式报错，不得静默映射。
5. 标准化、模型和缺失处理必须由训练集拟合的 Pipeline 完成。
6. 切分前生成稳定指纹，审计精确重复和近重复候选。
7. 记录重复判定规则、阈值、候选组数、清理前后行数及切分重叠数。
8. 同一重复组不得跨训练集和验证集分裂。
9. 同一次运行记录原始记录数、剔除数、最终训练集/验证集行数和标签分布。
10. 单次真实运行输出 `accuracy`、`F1-macro`、切分参数、模型参数和执行日志。

## 可复现检查命令

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest
Get-ChildItem -Recurse -File -Include voice.csv,*.voice.csv -ErrorAction SilentlyContinue |
  Select-Object FullName,Length,LastWriteTime
Get-ChildItem -Recurse -File -Include '*.py','*.md','*.csv','*.json','*.jsonl' -ErrorAction SilentlyContinue |
  Select-String -Pattern 'train_test_split|Stratified|voicegender|Voice Gender|F1-macro|accuracy' |
  Select-Object Path,LineNumber,Line
