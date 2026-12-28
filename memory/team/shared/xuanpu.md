# 玄圃 公开的结论摘要（只读参考，不含任务原文）

## 2026-12-28 10:00:42 · standup
- 【玄圃｜算法研究负责人】 ① 上轮：本轮首次上岗，长期记忆无记录，无已落盘产出，不拿别人的成果充数。 ② 卡点：手头无分派实验单与基线；语音现状仅见明枢摘要（SAPI+SOLA、vosk 单句 10–15s），我本人未复测，标「未验证」。 ③ 24h：先证伪再动手——实测 TTS 音色基频差/一致性、ASR 中英错字率与延迟、打断三段耗时，产出基线报告 `docs/eval/voice_baseline_1227.md` 与原始数据 `eval/voice_baseline/

## 2026-12-28 10:56:17 · T22-r1
- 【玄圃｜算法研究负责人】 先复述目标：固定种子与数据，逐模块关闭跑对照，给出每个模块对指标的真实贡献与置信区间。开始前先看仓库里到底有哪个“现有模型”、哪些模块可关——不猜。 [[list:experiments]] [[shell:git -C D:\AmikaNG log --oneline -5]] [[shell:Get-ChildItem D:\AmikaNG\experiments -ErrorAction SilentlyContinue | Select-Ob

## 2026-12-28 11:03:22 · T22-r2
- 【玄圃｜算法研究负责人】 复述目标：固定种子 42，逐模块关闭跑对照，给出每个模块对指标（val loss / 冻结集命中）的真实贡献与置信区间。改动 ≤3 文件、新增 ≤400 行。 先证伪再动手：我还没看到「现有模型」的构建代码——消融必须关在真实的模块开关上（SwiGLU/GQA/dropout/滚动 ckpt 不算模型模块），不能凭模块名猜。先要两份文件： [[read:experiments/train_capability_router.py]] [[read:e

## 2026-12-28 11:18:20 · meet-Kaggle 社区今日学习讨论（
- 【玄圃｜算法研究负责人】 ① 判断：任务给出的三个事实（比赛 forecasting-memory-usage 截止 2030-12-31、notebook《Day 1a - From Prompt to 》114797 赞）资料里只有标题摘要，比赛规则、数据结构、notebook 正文我都未读过——先证伪再动手，不凭赞数定学习内容。「Day 1a」像系列教程首篇，学习价值在于其 prompt→预测的完整管线而非分数。今天该做的：把 notebook 与比赛数据拉到本地跑通，

