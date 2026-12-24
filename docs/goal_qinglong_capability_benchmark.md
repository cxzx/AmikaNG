# 对标目标清单：华智冰项目级能力 × 开源路线达成判定（实体仅为东方青龙·龙女）

目标来源：用户指定的 Google 检索意图「AI虚拟学生华智冰 开源」。
**方向澄清（用户三次强调）**：研发/开发方向最终对标华智冰项目（持续学习、按阶段成长、
创作/推理/编程/情感交互能力成长路线），但本产品不是「虚拟学生」，也不做
「华智冰式虚拟学生 × 东方青龙化身」拼接；实体只仅仅是东方青龙（龙女），
不是华智冰、不做其化身/复刻。
结论先行：**华智冰的"大脑"部分有开源对标（悟道宣称完全开源、GLM 系开源），
"形象/声音/情感框架"部分（小冰框架）不开源**——因此青龙路线 = 开源思想借鉴 + 全自研替代，
不复制、不引用任何第三方源码（clean-room 硬约束）。

## 1. 华智冰公开能力 → 青龙自研映射与达成判定

| 华智冰公开能力/规划 | 公开来源 | 青龙自研对应 | 当前状态 | 验收口径 |
|---|---|---|---|---|
| 诗词/文本创作 | 清华发布会、智源报道 | selfmodel 主核 + maker 内容生成 | 已实现（小语料级） | 固定评测集 loss/top1 配对显著 |
| 绘画创作 | 发布会作品展示 | 即梦/小云雀创作通道 + 自研 mm_lite 视觉投影 | 部分（生成靠托管创作插件；自研视觉编码器已梯度校验） | 多模态对齐 hit@1 提升红线 |
| 音乐/作曲 | 小冰框架报道 | voicebank 韵律 + seed-music 通道 | 部分（韵律自研；作曲走托管通道） | 韵律参数随情绪单调变化（已测） |
| 数学/语文等学科能力（大二规划） | 培养规划报道 | 课程学习 curriculum.stages + 回放防遗忘 + growth.py 学期门禁 | 已实现未实跑成长红线 | --growth 快照序列 + memory_retention≤1.15 |
| 持续学习/成长（"丰富增强模型而非重训"） | 培养规划原话思想 | train.py 课程+回放+快照续训 + growth.py 学期账本（growth.status/record/plan） | 已实现（架构闭环已测） | 成长曲线 eval_loss 单调下降趋势 + 旧知识保持 + 学期晋级有记录 |
| 对话/情感交互、三种表情 | 发布会表情设计投影 | pet_emotion 状态机 + presence_cast 接线 | 已实现已测（6 例） | 事件→标签滞回不抖动；渲染帧随情绪变化 |
| 虚拟形象/口型/实时视频 | 小冰专有（不开源） | 自研 2.5D/3D 软件渲染 + 投屏服务 | 已实现（非真人脸路线） | 投屏回归 21 例通过 |
| 声音/演唱 | 小冰专有（不开源） | voicebank 自研韵律 | 部分 | 情绪→pitch/rate/breath 映射已测 |

## 2. 开源对标（只学思想，登记不引用源码）

- **悟道（智源）**：宣称完全开源（预训练框架 + WuDaoCorpora）。借鉴思想=「框架+语料双开源、
  培养式续训」→ 对应我们的 train kit + 语料收集通道 + 课程续训。
  来源：https://www.tsinghua.edu.cn/info/1181/84994.htm 、https://m.36kr.com/p/1260930351514245
- **GLM 系（THUDM 开源）**：借鉴思想=开源权重+可续训生态 → 对应检查点快照/续训接口。
  来源：https://m.zhidx.com/p/274376.html
- **小冰框架**：**不开源**（形象/声音专有；2021-10-19 官方回应演唱视频非仅换脸）。
  → 情感/形象/声音全部自研替代（pet_emotion / presence_cast / voicebank）。
  来源：http://news.qq.com/rain/a/20211019A075EI00 、http://www.techweb.com.cn/internet/2021-06-03/2842684.shtml
- **OpenAvatarChat**：模块化 ASR/LLM/TTS/Avatar 可插拔 + 双工打断思想 → gateway/presence_cast 分层。
  来源：https://gitee.com/humanaigc-engineering/OpenAvatarChat/blob/main/README.md
- **CyberVerse**：单照片→实时对话、idle 呼吸、persona memory+RAG 思想 → pet_emotion idle 漂移 + 记忆模块。
  来源：https://opentoolteam.com/Lynpoint/CyberVerse 、https://pyshine.com/CyberVerse-Open-Source-Digital-Human-Agent-Platform/
- **LiveTalking/OpenTalking**：产线工程距离论（真实感口型/驱动帧率）→ 登记为差距项，不承诺真人级口型。
  来源：https://livetalking-doc.readthedocs.io/en/latest/usage.html
- **gpt-oss / Meta / Claude 等旗舰**：部署与评测思想已登记于 cleanroom_oss_landscape_2026.md（MoE 均衡、
  投机解码、KV 压缩、评测中立性），本清单不重复。

## 3. 达成判定（诚实口径）

> 组合架构基线：`docs/architecture_qinglong_assistant_multimodal.md`（ADR-015），明确青龙 AI 助理 + 自研多模态超模的 L0–L5 分层、接口契约与数据-训练-评测-成长飞轮；实体仅为东方青龙（龙女）。

- **已达成**：成长式续训机制、成长闭环架构（growth.py 学期账本 + 能力门禁 + 自研训练计划，
  见 `docs/architecture_review_2026-12.md` ADR-013）、情绪交互闭环、自研多模态对齐器（InfoNCE 双塔）进评测红线、
  零 GPU 依赖的虚拟形象投屏；主核回归与新增测试全过。P1 云端续训（2026-12-23）：扩语料 7644 对 + 低学习率续训，固定 gate_loss 2.1221→1.3444、val_loss 1.7247（真实评测日志留档）。
- **部分达成**：创作能力依赖托管创作插件（自研编码器已校验但未大规模训练）；
  学科能力仅小语料课程级，未达华智冰演示规模；多模态编码器尚未与 P1 检查点端到端联合训练。
- **未执行/差距**：真人级口型与演唱视频（小冰专有路线，不做换脸欺骗类内容）、
  长上下文评测、GPU/云侧吞吐评测；成长红线待 --growth 实跑结果登记。
- **准出规则**：红线失败即不准出；配对显著才宣称收益；未执行项显式标注（eval_harness 已内置）。