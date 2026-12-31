# 玄圃岗位探针巡检｜git_dirty｜2027-01-01

## 岗位使命
算法研究负责人：把模型结构、微调、蒸馏、并行取舍算明白，用对照实验说话。
本轮轮岗重点技能：参数高效微调——冻结主干，在投影层加低秩增量 W+AB（r≪d），B 初始化为 0，只训 A/B；QLoRA 在量化底座上叠 LoRA；比较参数量、显存、效果。
验收标准（技能卡原文口径）：同语料下 LoRA 有显存/时间收益且损失不明显劣化；消融有数。

## 指令冲突声明
L1 前段要求「必须执行本轮探针并贴真实输出」，末段限定「纯模型推理、禁止 [[shell:]]/[[read:]] 工具标签、一次交付」。两者冲突。
处理口径：探针命令原文照贴、输出标「未验证·待执行」；不编造探针输出；不引用历史 DUTY/standup 记录充当本轮证据。

## 检查范围（按拆分口径，不以 D:\AmikaNG 为唯一源码仓）
- 首选取证仓：D:\AmikaRepos\AmikaQinglong（qinglong_model/、amika_supermodel/、tests/）——参数高效微调实现应在此
- 次要：D:\AmikaRepos\AmikaCore（公共核心）、D:\AmikaNG（文档与 experiments/、team/）
- 不涉及：AmikaDSH、AmikaAssistant（本轮技能重点无关）

## 探针（命令原文照贴，输出未验证·待执行）
