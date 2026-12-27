# AmikaNG 产品路线（团队排计划必读）

产品有**两条线，都是产品**，不许只做其中一条：

- **A 线 超级大模型（自研主核，track=model）**：`amika_ng/selfmodel/` 里的模型本体、训练、语料、量化、评测，以及 `supertrain.py`、`deploy.py`、`cli_selfmodel.py`、`cli_deploy.py`。这是"我们自己会长的模型"，不是外面 API 的包装。
- **B 线 龙女桌面助手（产品形态，track=app）**：互动事件、表达状态机、语音呈现、桌宠与界面。这是用户能摸到的产品形态。

产品实体仍是**东方青龙（龙女）**；不是华智冰、不称"虚拟学生"、不做他人化身。能力路线参考公开的持续学习/阶段成长做法，只学思想不复制代码与素材。

排计划硬性要求：**5 条里 ≥2 条 product，且其中至少 1 条属 model 线**；其余才排 infra（测试/调度器/文档）。

## A 线：超级大模型里程碑

| 交付物 | 落点 | 验收标准 |
| --- | --- | --- |
| 训练课程与阶段检查点（先小步可复现） | `amika_ng/selfmodel/train.py` + `supertrain.py` | 固定 seed 两次跑出同一 loss 曲线；检查点可加载续训 |
| 语料管线质量闸（去重/污染/长度分布/许可证字段） | `amika_ng/selfmodel/corpus*.py`、`training_data.py` | 每个语料源输出统计报告；不合格样本被拦下并计数 |
| 量化与推理成本（MXFP4 块量化思想自研实现） | `amika_ng/selfmodel/weight_quant.py` | 量化前后困惑度对比 + 显存/延迟实测，给出可回滚开关 |
| 评测闸门（judge_eval 接入 eval_harness） | `amika_ng/selfmodel/judge_eval.py`、`experiments/` | 判定器不通过不许"准出"；评测结果入成长账本 |
| 模型卡（能力/局限/数据来源/评测分数） | `docs/model_card.md` | 每次准出更新，数字必须来自实跑 |
| 云端训练接力（Kaggle/Colab kit 复现） | `experiments/`、`scripts/` | 一条命令能起训练；失败原因写清，不含凭据 |

## B 线：龙女助手 M1 互动 MVP

目标：用户在桌面上能"看得见、听得见、聊得动"龙女，一次对话有完整的感知→记忆→表达→呈现闭环。

| 交付物 | 落点（相对仓库） | 验收标准 |
| --- | --- | --- |
| 互动事件协议（文本 token / 情绪 / 口型 / 动作事件流） | `docs/design/interaction_protocol.md` + `amika_ng/interaction/events.py` | 有 schema、有示例事件序列、有单元测试 |
| 龙女表达状态机（平静/好奇/开心/困惑/关心 五态 + 转移条件） | `amika_ng/expression/state_machine.py` + 测试 | 给定事件序列输出确定的情绪轨迹；无外部依赖 |
| 对话面板接入表达状态（随情绪换表情/配色） | `amika_ng/ui/` 现有面板 | 截图或 UI 测试证明状态变化可见 |
| 桌宠互动事件回传（摸头/拖拽/点击 → 事件） | 桌宠窗口模块 | 事件进入 interaction 层并被记录 |
| 首启体验设计稿（开机问候、能力自述、第一句话引导） | `docs/design/onboarding.md` | 文案 + 布局 + 交互说明，可直接照做实现 |

## B 线：M2 语音与呈现

- TTS 接线：文本 + 情绪 → 语速/音高参数 → 播报；口型事件与音频对齐（`docs/design/tts_lipsync.md`）。
- 呈现分级：立绘+表情口型 → Live2D → 实时视频驱动；每级都要有降级可用路径。
- 语音回归：噪声、回声、打断、长句四类用例进 `tests/`。

## 共同：成长与评测飞轮

互动 → 记录 → 评测筛选 → 课程学习 + 旧任务回放 → 新权重 → 成长账本 → 再上线。每一步都要有可查记录（`docs/design/growth_ledger.md`）。

## 约束

- clean-room：只学公开思想，不复制第三方源码/素材；AI 生成内容标注来源。
- 每个任务必须写清：落点文件、验收方式、降级路径。没有验收方式的不许进计划。