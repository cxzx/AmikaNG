# 前沿扫描 T247｜约束解码（Structured Decoding）与龙女表情动作协议的对齐

日期：2026-12-30｜任务：T247｜状态：初稿（含未验证项，见标注）

## 一、结论
近期公开进展中最值得跟进的一条：**推理时约束解码（Constrained Decoding）**，
代表工作：
- XGrammar: Flexible and Efficient Structured Generation Engine (MLSys 2025)
- Outlines（开源项目，dottxt-ai/outlines）
- vLLM 的 guided_json / structured outputs 接口

它把 JSON Schema/CFG 编译到解码过程，使模型输出 100% 语法合法、可被下游直接解析。
【出处状态】论文名与项目地址来自我的语料记忆，本轮未联网复核，标注：未验证。
下一轮可用 `python tools/lit_search.py constrained decoding xgrammar` 拉原文补 DOI/URL。

## 二、与产品的直接相关点
- 团队已有「龙女表情动作协议」（溯源：任务记录 2026-12-30，协议正文在拆分仓中，本轮未读，待核实）。
- 协议类输出的常见故障：模型输出格式漂移 → 下游解析失败 → 表情/动作静默丢失。
- 约束解码把协议编译为 schema，在生成阶段保证可解析，把这一类故障的来源消掉。

## 三、落地方案（三步）
1. 从 AmikaQinglong / AmikaAssistant 读取表情动作协议实际定义，编译为 JSON Schema。
2. 推理接入：
   - 本地推理：vLLM guided_json（内置 XGrammar 后端），改一个 API 参数；
   - API 模型：structured outputs / 函数调用 schema 参数。
3. 下游解析器保留兜底日志，约束开启后记录剩余异常（应≈0）。

## 四、成本
| 项 | 估计 | 状态 |
|---|---|---|
| 代码改动 | 预计 <200 行（schema + 接入 + 测试） | 未验证，需读实际推理入口 |
| 延迟 | 中等 schema 接近零开销，复杂 schema 轻微 | 未验证，需本仓实测 |
| 训练成本 | 0（纯推理侧） | 确定 |

## 五、风险
1. 约束过严导致措辞僵硬 / 枚举过长挤占上下文 → 只约束动作表情块，正文放开。
2. vLLM guided decoding 后端随版本变更 → 锁定版本。
3. 约束保证合法不保证选对表情 → 仍需评测集测表情选择准确率，勿混淆两个指标。

## 六、下一步
1. 读协议定义，产出 schema（AmikaQinglong/AmikaAssistant）。
2. lit_search 拉论文原文入 docs/academic/，补全 DOI/URL。
3. A/B 200 条：约束开/关，对比解析成功率与延迟；结果回写本文件附录。

## 七、本轮限制声明
本轮为纯推理单轮、禁用联网/读盘工具标签，故未能产生真实命令/抓取日志。
文中所有「未验证」项为推断，非资料事实；与 L2 资料无冲突。
