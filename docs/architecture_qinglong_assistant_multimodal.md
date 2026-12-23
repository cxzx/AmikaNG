# 青龙 AI 助理 × 自研多模态超级大模型：统一架构设计（2026-12-23）

## 0. 方向与身份口径（不可改写）

- **产品实体只仅仅是东方青龙（龙女）**：品牌、人格、桌宠/数字人形象、语音与界面均归东方青龙（龙女）。
- **不是华智冰**：不把产品称为「虚拟学生」，不做「华智冰式虚拟学生 × 东方青龙化身」的拼接叙事，不借用其名称/形象/身份，也不复制任何第三方源码。
- **能力路线对标华智冰项目**：只借鉴公开报道中的能力成长目标——持续学习、按学期阶段成长、创作/推理/编程/情感交互、数据与知识双轮、多模态感知；全部 clean-room 自研并以固定评测证据为准。
- 本设计是对 `docs/direction_virtual_student_qinglong.md` 与 `docs/goal_huazhibing_opensource_benchmark.md` 的架构落地；身份口径由文档断言与单测共同锁定。

## 1. 设计原则

1. **单一身份源**：人格/系统提示/界面文案共享同一青龙身份，禁止在业务层硬编码其他角色名。
2. **单一助理入口**：所有前端只能经 `superbody.SuperMultimodal`（或 `gateway` 的 OpenAI 兼容端点）进入助理编排层，不得直接调用模型核心内部类。
3. **模型可替换**：文本/多模态核心通过 `resolve_brain()` 与后端适配器接入，支持本机自研超模与云端 P1 检查点，前端不感知模型实现。
4. **能力注册与风险分级**：所有工具/能力走 `CapabilityDispatcher`，中高风险动作需显式确认；工具结果与模型回复都必须过质量门。
5. **证据化成长**：成长账本只接受固定评测集/红线评测产出的真实指标，禁止手填虚高分数晋级。
6. **clean-room 与审计**：`amika_ng/selfmodel` 主核不直接依赖 torch/tensorflow/jax，不跨层导入 UI/CLI/gateway/interpret；由 `scripts/audit_architecture.py` 强制检查。
7. **本地优先、云端接力**：小设备可本地推理/降级；大训练走 Kaggle/Colab 接力，检查点经哈希清单回传并登记。

## 2. 目标分层架构

```mermaid
flowchart TD
    subgraph L1["L1 交互入口层（无状态适配器）"]
        UI["desktop_ui / pet_app / pet_assistant"]
        CLI["cli / cli_*"]
        GW["gateway（OpenAI 兼容 API）"]
        WEB["webui / 移动端"]
    end

    subgraph L0["L0 身份与安全边界（横切）"]
        ID["青龙身份与人格契约\n仅东方青龙（龙女）"]
        POL["风险分级 / 确认 / 质量门\nreply_quality"]
    end

    subgraph L2["L2 青龙助理编排层"]
        SB["superbody.SuperMultimodal\nchat / perceive / recall / remember / act"]
        MEM["memory_store 长期记忆"]
        EMO["pet_emotion 情绪状态机"]
        AG["agent 工具编排"]
        CAP["capabilities 能力调度器"]
        GROW["growth 成长账本"]
    end

    subgraph L3["L3 自研多模态超模核心（selfmodel，NumPy 主核）"]
        BR["brain / inference_runtime\n大脑解析与推理"]
        TXT["model / latent_moe\n文本主干"]
        MMIO["multimodal_io 原生预处理"]
        MMC["multimodal_core + mm_lite\n视觉/音频编码器 + 投影器"]
        ALIGN["multimodal_alignment\n图文/音文对比对齐"]
        P1["P1 云训练检查点\nbest.npz + tokenizer + meta"]
    end

    subgraph L4["L4 能力与工具层"]
        TOOLS["maker / academic / coding / business /\nIoT / 本机软件 / 托管创作通道"]
    end

    subgraph L5["L5 数据-训练-评测-成长飞轮"]
        DATA["corpus / corpus_ext /\nbuild_expanded_corpus / 书库 / 公开语料"]
        TRAIN["selfmodel/train.py 课程+回放\ntools/p1/train.py 云训练 kit"]
        EVAL["eval_harness + 固定 eval_gate\nprompt_eval 提示可靠性"]
    end

    UI --> SB
    CLI --> SB
    WEB --> SB
    GW --> SB
    SB --> ID
    SB --> POL
    SB --> MEM
    SB --> EMO
    SB --> AG
    SB --> CAP
    CAP --> TOOLS
    SB --> BR
    BR --> TXT
    BR --> MMC
    MMC --> MMIO
    MMC --> ALIGN
    P1 --> BR
    DATA --> TRAIN --> EVAL --> GROW
    EVAL --> P1
    GROW --> TRAIN
    GROW --> SB
```

## 3. 分层职责与边界

| 层 | 现有模块 | 职责 | 禁止事项 |
|---|---|---|---|
| L0 身份/安全 | `persona`、`pet_emotion`、`reply_quality`、`superbody` 风险确认 | 统一青龙身份、情绪与人设；中高风险确认；退化/幻觉质量门 | 业务层不得写入「华智冰」「虚拟学生」身份；不得绕过确认执行高风险动作 |
| L1 交互入口 | `desktop_ui`、`pet_app`、`pet_assistant`、`cli_*`、`gateway`、`webui` | 接收文本/语音/图像/屏幕并展示结果；只做协议适配 | 不得直接导入 `selfmodel` 模型权重/训练代码；不得绕过 `SuperMultimodal` |
| L2 助理编排 | `superbody.SuperMultimodal`、`agent`、`capabilities`、`memory_store` | 意图识别、上下文/记忆装配、模型路由、工具调用、质量门、情绪/身体反馈 | 不得把训练/评测逻辑塞进对话热路径；不得让工具直接改模型权重 |
| L3 自研多模态超模 | `selfmodel/*`、`brain.py`、`multimodal_core.py`、`mm_lite.py`、`multimodal_io.py`、`multimodal_alignment.py`、`P1` | 文本/视觉/音频编码、对齐、生成与推理；提供统一 `ModelBackend` 能力 | 主核不得直接依赖 torch/tensorflow/jax；不得反向依赖 UI/CLI/gateway |
| L4 能力/工具 | `maker`、`academic*`、`coding_skills_pack`、`business`、`localapps`、托管创作插件 | 领域能力实现；由调度器按风险级别调用 | 不得自带第二套身份提示；不得未经调度器直接暴露给前端 |
| L5 飞轮 | `corpus*`、`tools/p1/build_expanded_corpus.py`、`tools/p1/train.py`、`eval_harness`、`prompt_eval`、`growth.py`、`deploy.py` | 语料→训练→固定评测→成长账本→晋级/部署的闭环 | 未过评测红线不得宣称「成长」；未实际执行的任务必须标记未执行 |

## 4. 关键接口契约

### 4.1 助理回合 `AssistantTurn`

```
输入：渠道(UI/CLI/Gateway) + 文本 + 可选 perception(image/audio/screen/camera) + 历史/记忆
流程：
  1. 身份/系统提示注入（青龙龙女人格 + 当前情绪）
  2. perception → selfmodel.multimodal 条件融合
  3. memory.recall → 上下文记忆
  4. resolve_brain() → 本机自研超模（或显式配置的云/外部后端）
  5. 解析工具意图 → CapabilityDispatcher（低风险直行，中高风险确认）
  6. reply_quality 退化/事实门 → 记忆落库 / 情绪与身体反馈 / TTS
输出：回复文本 + 来源(模型/工具/记忆) + 情绪/动作 + 质量门状态 + trace 元数据
```

### 4.2 模型后端 `ModelBackend`

- 统一 `generate(messages, max_tokens, temperature)` 与 `capabilities()`；当前由 `superbody.resolve_brain()` 解析为 `SuperModelBackend`（`supermode.py`）。
- 多模态扩展接口：`encode_image` / `encode_audio` / `align_image_text` / `align_audio_text`，由 `selfmodel/multimodal_core.py`、`mm_lite.py`、`multimodal_alignment.py` 提供。
- P1 云检查点通过 `deploy.py` 的清单（`schema/name/version/engine/model.sha256/files/hardware/service`）登记，不把大权重直接写进仓库。

### 4.3 能力调度 `CapabilityDispatcher`

- 元数据：`name`、`module`、`handler`、`risk`（low/medium/high）、`description`。
- 调用：`superbody.invoke_capability(name, args, confirm=...)`；中高风险无确认必须拒绝并返回说明。
- 审计：新增能力自动进入 `selfmodel/toolbox.py` 覆盖率检查。

### 4.4 成长证据 `GrowthEvidence`

- 指标来源：`experiments/eval_harness.py`（固定评测集 loss/top1/配对 CI/记忆保持）+ `selfmodel/prompt_eval.py`（提示敏感性与跨问法一致率）。
- 红线：`gradcheck`、禁外部 ML、身份口径、`retention_ratio <= 1.15`；红线失败不得晋级。
- 落盘：`growth.py` 的 6 学期账本（year1-fall → year4）只记录评测结果与 `source` 证据。

## 5. 当前实现与优化项

### 5.1 已落地（本轮之前）
- 模块化单体：入口层 → `SuperMultimodal` 编排 → `selfmodel` 主核 / 能力工具箱；审计 216 模块（70 主核 + 146 工具箱），覆盖率 100%，外部 ML 违规 0、跨层违规 0。
- 多模态基础件：`multimodal_io`（图像/音频预处理）、`multimodal_core`（视觉/音频编码器 + 多模态 Transformer）、`mm_lite`（轻量投影/网格池化）、`multimodal_alignment`（图文/音文对比对齐）。
- 助理主链：`superbody.chat` 已串起感知融合、长期记忆、青龙人格/情绪、大脑调用、质量门、语音/身体反馈；`gateway` 提供 OpenAI 兼容端点。
- 成长闭环：`growth.py` 6 学期账本 + 能力门禁；`eval.prompt_reliability` 已入能力调度器。

### 5.2 本轮架构优化（P0，本次完成）
1. **统一架构基线**：新增本文档，明确 L0–L5 层职责、边界、接口与飞轮；作为青龙助理 + 多模态超模的组合架构单一入口。
2. **身份契约收紧**：文档与测试同时锁定「实体仅为东方青龙（龙女）」；明确排除「华智冰 / 虚拟学生 / 化身」叙事。
3. **多模态路径显式化**：将 `multimodal_io → multimodal_core/mm_lite → multimodal_alignment → superbody.perceive/chat` 定义为唯一多模态链路；禁止再新增平行分析入口。
4. **模型资产登记**：P1 云训练结果必须带 `eval_gate` 指标与 `sha256` 清单才算可晋级资产；训练/评估/成长账本链路可追溯。
5. **审计与门禁**：`scripts/audit_architecture.py` + 架构契约测试纳入回归；任何跨层直连或身份漂移即失败。

### 5.3 下一步（Proposed，未执行项明确登记）
- P1：为 `SuperMultimodal` 增加可选的 `multimodal_bridge` 适配器，把实际训练后的视觉/音频编码器接入 `chat`（当前主链已融合 `multimodal` 条件，但编码器权重尚未绑定到 P1 检查点）。
- P1：把 P1 检查点的固定 `eval_gate`/成长指标自动写入 `growth.py` 账本，替代人工 `growth record`。
- P2：在 P1 云训练 kit 中补齐 curriculum/replay/快照评测（当前自研 NumPy 训练器已有，云端 kit 尚未同步）。
- P2：情绪状态 → 龙女表情/动作/语音韵律的映射扩展为可测的 6 情绪档位。

## 6. 本轮实测证据

- P1 扩展语料低学习率续训（2026-12-23）：语料 7644 对（6880 训练 / 764 验证，剔除固定评测门 12 条 prompt），从 `best.pt`（step900，gate 2.1221）继续，`lr=6e-5, warmup=100, steps=3000`；最终 **val_loss 1.7247，gate_loss 1.3444**（较 2.1221 显著下降），`best.pt` 与 `best.npz` 已产出。
- 架构审计：`AmikaNG 架构审计: OK; 216 模块 = 70 主核 + 146 工具箱; 覆盖率 100%; 外部 ML 违规 0; 跨层违规 0; 旧推理残留 0`。
- 身份测试：`tests/test_selfmodel_growth.py` 与 `tests/test_selfmodel_prompt_eval.py` 保持通过；新增契约测试锁定本文档关键条款。

## 7. 风险与诚实边界

- 多模态编码器虽已实现并梯度校验，但尚未与 P1 检查点联合训练；当前 `superbody` 的视觉/音频条件融合不等同于端到端多模态大模型。
- 成长账本尚无自动评测回填；P1 扩语料结果来自固定 gate，但未替代完整 `eval_harness` 成长曲线与记忆保持评测。
- 云端训练依赖 Kaggle/Colab 配额与网络；权重需下载/登记后本机才可复现，存在版本漂移风险（用 `deploy.py` 清单哈希缓解）。