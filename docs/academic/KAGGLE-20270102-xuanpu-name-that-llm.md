# name-that-llm 提示词复现基线

## 结论
- 本轮建立的是可复现基线骨架，不宣称任何未实测分数。
- 复现主线：先固定模型与提示词，再冻结 voicegender 切分，最后记录预测准确率和置信口径。
- 《Day 1a - From Prompt to 》只记录到资料给出的标题主干；完整比赛标题、notebook 代码和公开结论均未从资料中取得，标记为未验证。
- 当前冻结集指标：未验证，0 组已实测；不得填写为目标分数、预期分数或历史分数。

## 资料与证据等级
| 内容 | 来源 | 等级 | 状态 |
|---|---|---|---|
| 比赛 name-that-llm、截止日 2027-01-14、数据集 voicegender | `prompt-94528-1798877943403.txt` 的会议摘要段落 | C：资料快照 | 已核对，未实跑 |
| notebook《Day 1a - From Prompt to 》及“114986 赞” | 同上会议摘要段落 | C：资料快照 | 标题与热度已记录，正文未取得 |
| 提示词复现基线交付要求 | 同上 L1 与推理层任务段落 | C：任务原文 | 已核对 |
| 目标仓职责：AmikaCore/AmikaQinglong/AmikaTeam | 同上任务上下文 | C：资料快照 | 待本机仓库核验 |
| 已实测指标、模型哈希、冻结集行数 | 未找到可核实文件或日志 | D：缺失证据 | 未验证 |

证据等级说明：C 表示只在任务快照中核到原文；D 表示材料缺失，不能据此声称完成复现。

## Notebook 主线：From Prompt to
资料只给出主线名称，不含正文，因此按 clean-room 方法复现，不引用原实现：

1. 将每个待判别文本输入固定为模型可读提示词。
2. 先定义模型身份候选集合和输出格式。
3. 要求模型只返回候选标签或结构化标签；禁止自由叙述进入指标。
4. 固定温度、top-p、随机种子和最大输出长度。
5. 对 voicegender 做确定性切分，禁止训练集泄漏到验证集或冻结集。
6. 对原始预测、标准化预测和人工复核三者分别记账。
7. 输出混淆矩阵、准确率、宏平均指标、每模型召回率和拒绝率。
8. 冻结集指标只允许在冻结后核一次，不允许反复以分数反推提示词。

当前未验证项：
- notebook 的完整标题；
- 原始数据字段；
- 模型候选集合；
- 原始切分比例；
- 温度、top-p、种子；
- 评价脚本；
- 冻结集哈希；
- 所有已实测指标。

## voicegender 基线口径
基线分为固定文件清单和固定切分规则：

- 输入：voicegender 原始数据集。
- 基线模型：未从资料中找到具体名称或版本，标记为未验证。
- 提示词版本：`prompt-v0-freeze-20270102`。
- 输出格式：候选标签或明确的无效输出标记。
- 切分：训练集、验证集、冻结集三集合互斥。
- 冻结集：冻结前不得用于提示词选择、阈值选择或提示词回归。
- 确定性要求：固定种种子、采样参数和批处理顺序。
- 主指标：accuracy、macro_precision、macro_recall、macro_f1。
- 辅助指标：valid_output_rate、refusal_rate、split_leakage_check。
- 数字口径：全部以分母可见的原始计数计算，不使用心算或无日志比例。

冻结集指标模板：

| 指标 | 实测值 | 状态 | 证据 |
|---|---:|---|---|
| 冻结集样本数 | 未验证 | 未执行 | 无有效日志 |
| Accuracy | 未验证 | 未执行 | 无有效日志 |
| Macro precision | 未验证 | 未执行 | 无有效日志 |
| Macro recall | 未验证 | 未执行 | 无有效日志 |
| Macro F1 | 未验证 | 未执行 | 无有效日志 |
| Valid output rate | 未验证 | 未执行 | 无有效日志 |
| Refusal rate | 未验证 | 未执行 | 无有效日志 |
| Split leakage | 未验证 | 未执行 | 无有效日志 |

## 提示词冻结清单
冻结前至少记录：

- 完整提示词文本的 SHA-256；
- 模板变量；
- 模型名称与不可变版本标识；
- API 或本地推理参数；
- 随机种子；
- 运行时间；
- runner 和 commit SHA；
- 数据集名称与文件哈希；
- 数据切分哈希；
- 冻结集是否在提示词迭代中只读；
- 原始模型输出和标准化标签。

## 复现命令
命令以仓库根目录为工作目录。以下命令只负责取证和建立可审计日志，不写入凭据：

```powershell
Set-Location C:\Users\Terry\DoubaoWork\AmikaTest
Get-FileHash prompt-94528-1798877943403.txt -Algorithm SHA256
Get-ChildItem -Recurse -File -Filter "*voicegender*" |
  Select-Object FullName,Length,LastWriteTime
Get-ChildItem -Recurse -File |
  Where-Object { $_.Name -match "name-that-llm|Day 1a|voicegender|freeze|冻结" } |
  Select-Object FullName,Length,LastWriteTime
