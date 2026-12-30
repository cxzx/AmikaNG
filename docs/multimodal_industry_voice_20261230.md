# 多模态行业融合、语音回合与文献补查（2026-12-30）

## 一、本轮文献（只登记思想与来源，不复制第三方源码/模型）

1. **On Domain-Adaptive Post-Training for Multimodal Large Language Models**
   - 来源：https://aclanthology.org/2025.findings-emnlp.17/ ；https://arxiv.org/abs/2411.19930
   - 可复用思想：用领域图像-说明对生成并过滤视觉指令数据（generate-then-filter）；领域适配用单阶段后训练往往比照搬通用两阶段更有效；离线评测必须按领域任务拆分。
   - 对青龙的启发：80M 多模态阶段应先建立“行业图像/文档 → 指令数据 → 过滤去重 → 单阶段对齐训练”的流水线，并用行业任务门禁验收。

2. **Orion: A Unified Visual Agent for Multimodal Perception, Advanced Visual Reasoning and Execution**
   - 来源：https://arxiv.org/abs/2511.14210
   - 可复用思想：视觉 Agent 不靠单一 VLM 硬答，而是编排 OCR、检测、几何分析等专用工具，再执行多步任务。
   - 对青龙的启发：当前 10M/80M 文本权重不应假装原生视觉；看图问题走自研 `vision/OCR` 工具链并保留结果字段，等权重多模态化后再切回本体。

3. **DocLens: A Tool-Augmented Multi-Agent Framework for Long Visual Document Understanding**
   - 来源：https://arxiv.org/html/2511.11552
   - 可复用思想：长文档先定位证据页/元素，再放大 OCR 和局部理解，减少幻觉。
   - 对青龙的启发：行业图片/报表先抽取可读文字和区域，再交给行业专家路由；没有证据时明确标注未知。

4. **Step-Audio: Unified Understanding and Generation in Intelligent Speech Interaction**
   - 来源：https://arxiv.org/abs/2502.11946
   - 可复用思想：语音理解与生成统一建模；语音数据引擎与指令控制（语种/情绪）分离。
   - 对青龙的启发：语音回合先实现“ASR→文本模型→TTS”可审计管线，再逐级升级为共享权重的语音语言模型。

5. **Stream-Omni: Simultaneous Multimodal Interactions with Large Language-Vision-Speech Model**
   - 来源：https://arxiv.org/pdf/2506.13642v1.pdf
   - 可复用思想：视觉用序列拼接对齐文本；语音用 CTC 层维映射对齐文本，可用更少语音数据继承文本能力，并保留中间 ASR 文本。
   - 对青龙的启发：语音侧保留转写中间结果供审计；后续多模态训练采用 CTC 对齐而不是直接把语音 token 混进文本序列。

6. **DeepTalk: Towards Seamless and Smart Speech Interaction with Adaptive Modality-Specific MoE**
   - 来源：https://arxiv.org/html/2506.21864v2
   - 可复用思想：语音与文本用模态专属专家 + 联合训练，缓解原生多模态训练的灾难性遗忘。
   - 对青龙的启发：80M 多模态扩展采用轻量模态适配器/专家，不改坏现有 10M 文本权重能力；必须先做旧任务回放。

## 二、本轮落地

- `amika_ng/selfmodel/multimodal_industry.py`：把图像视觉分析（自研 `vision_engine/eyes`）、语音转写（自研 ASR）作为证据，融合进 `industry_experts` 行业任务书；自动识别问题中的国家/地区，门店/餐饮问题补足零售语境。
- `amika_ng/selfmodel/assist_tools.py`：确定性辅助工具路由（安全拒答、偏好记忆、算术、常用短语翻译、情绪标记、行业专家、礼貌改写、会议总结模板、工具选择 JSON），回复带 `assist_tool` 标记，不冒充参数权重能力。
- `amika_ng/selfmodel/voice_pipeline.py`：语音回合管线 `音频→自研 ASR/voice_studio→自研模型回答→可选自研 TTS`；识别结果标注低置信，TTS 走自研 `speech-neural` 引擎。
- `amika_ng/selfmodel/backend.py`：接入辅助工具、视觉看图回答、多模态行业融合、`voice_chat`；`chat()` 支持图像输入与音频输入。
- `amika_ng/agent.py`：新增 `industry_brief`、`multimodal_industry` 工具；Agent 原有 `voice_speak`、`voice_transcribe` 统一走 `voice_studio`。

## 三、当前真实边界

- 线上 10M 权重仍是纯文本（`multimodal=false`）；视觉/语音是工具链融合，不是本体参数能力。
- ASR 当前为自研 CTC 原型，`eval_cer≈0.9004`，转写只能作低置信弱证据；语音回复质量受此影响。
- 行业专家覆盖 30 个行业、6 大类、13 个区域；只给分析框架与证据清单，不编造实时市场数字。
- 下一步：构建行业图像/文档视觉指令数据并过滤去重；80M 多模态阶段加入模态适配器/CTC 对齐，通过行业、视觉、语音门禁后再切换线上权重。
