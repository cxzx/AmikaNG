# Amika-Super 技术交付与验证记录

## 1. 交付范围

项目：AmikaNG

本文件记录 Amika-Super 自研 NumPy Transformer 模型的部署能力、已声明的验证结果及后续核验事项。

本文依据 README.md 只读快照整理，不代表重新执行过测试。

## 2. 已有能力

根据 README.md：

- 自研 NumPy Transformer 超模：Amika-Super
- 模型架构：P1
- 模型规模：约 58.5M 参数
- 权重版本：v3，step3000
- 推理实现：纯 NumPy 前向计算
- 推理后端：amika_p1
- 权重文件：best.npz
- 部署引擎：amika-deploy/v1
- 网关接口：OpenAI 兼容 HTTP `/v1/chat/completions`
- 多模态接口：`SuperMultimodal.multimodal_status()`、`SuperMultimodal.multimodal_generate()`
- 成长账本：支持从 best.meta.json 导入真实 loss 指标

## 3. 部署流程

README.md 中声明的部署流程：

1. `amika-ng deploy plan --model-dir ./models/p1`
2. `amika-ng deploy apply --arch p1 ...`
3. `amika-ng deploy serve .amika-deploy`

注意：

- 第二条命令包含占位符，不可直接作为完整命令执行。
- 实际参数应以仓库当前 CLI 实现为准。
- 部署前须核实模型文件和元数据是否存在。

## 4. 验证状态

### README 已声明通过

- deploy verify
- P1 v3 本地推理
- OpenAI 兼容 HTTP 接口真实推理

### 待核实

- 当前代码与 README 描述是否一致
- best.npz 文件完整性
- best.meta.json 内容及版本
- 推理输出正确性
- ASR/TTS 实际集成状态
- 语音首包延迟与端到端延迟
- 口型与韵律同步效果
- 噪声、回声、断连及打断稳定性

上述待核实项目不得直接标记为通过。

## 5. 验收原则

1. 不使用模拟结果代替真实模型推理。
2. 不根据训练 loss 推断未经评测的能力分数。
3. 不将 README 中的历史验证声明视为当前环境的复测结果。
4. 所有性能结论必须附带测试环境、测试数据和原始记录。
5. 未完成验证的功能统一标记为「待核实」。

## 6. 后续分工建议

- 玄圃：算法验证方案、ASR/TTS 评测标准、音色一致性评估。
- 长庚：流式语音处理链路及服务端集成验证。
- 砚舟：模型权重、元数据及训练记录核对。
- 问渠：评测集与结果复核。
- 白露：客户端与语音回归测试。
- 松间：交付证据及技术文档归档。

以上为建议分工，尚不代表任务已分派。

## 7. 交付状态

文档内容：已编制。

实际仓库写入：待调度器落盘。

代码执行与测试：本次未执行。

最终验收：待核实。
