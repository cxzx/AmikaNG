# T393｜Name That LLM × AmikaNG

状态：调研完成；生产接入待验证
日期：2026-12-27
证据等级：A 官方；B 公开实验；C 工程假设

## 结论
建议开展离线模型指纹识别 PoC，不直接接入生产路由。

## 比赛任务【A】
从 18 个候选 LLM 中识别短文本的生成模型。
测试段落约 40～250 词，隐藏测试集约 4,000 条。
评测指标为 Balanced Accuracy，即各类别召回率的平均值。

来源：
https://www.kaggle.com/competitions/name-that-llm

## AmikaNG 适用性【C】
1. 路由审计：比较网关声明模型与输出指纹预测模型。
2. 模型漂移：监测输出特征变化。
3. 质量监控：只能提供辅助信号，不能代表正确性。
4. 实时路由：不宜直接采用输出归因结果控制当前请求路由。

## 公开证据【B】
公开 CPU 基线报告分组验证 Balanced Accuracy 约 0.324。
来源：
https://github.com/Rjaat/name-that-llm

公开 EDA 指出同系列模型难区分，外部数据存在分布差异。
来源：
https://www.kaggle.com/code/hasankaln/name-that-llm-eda

## 下一步【C】
使用网关真实输出及可信模型标签构建离线样本。
按提示词分组评测 Balanced Accuracy、各类召回率、
误报率、混淆矩阵和版本漂移。

## 风险
模型家族内混淆、数据分布变化、短文本失准、
额外计算成本及输出隐私风险。

## 验收边界
本次仅完成研究判断。
尚无 AmikaNG 仓库审计记录、真实网关测试或生产数据验证。
