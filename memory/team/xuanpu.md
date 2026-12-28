# 玄圃 的长期记忆

（岗位：算法研究负责人；本文件由调度器自动累积）

## 2026-12-28 10:00:42 · standup
- 接到的活：今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 ③ 接下来 24 小时要做什么。不超过 200 字。
- 结论要点：【玄圃｜算法研究负责人】 ① 上轮：本轮首次上岗，长期记忆无记录，无已落盘产出，不拿别人的成果充数。 ② 卡点：手头无分派实验单与基线；语音现状仅见明枢摘要（SAPI+SOLA、vosk 单句 10–15s），我本人未复测，标「未验证」。 ③ 24h：先证伪再动手——实测 TTS 音色基频差/一致性、ASR 中英错字率与延迟、打断三段耗时，产出基线报告 `docs/eval/voice_baseline_1227.md` 与原始数据 `eval/voice_baseline/`。

## 2026-12-28 10:56:17 · T22-r1
- 接到的活：【任务 T22｜优先级 2】职能｜给现有模型做一次消融，找出真起作用的模块 细节：固定种子与数据，逐模块关闭跑对照，给出每个模块对指标的真实贡献与置信区间。 触发原因：模块越加越多，没人验证哪些真有用 交付要求：给出结论、证据（文件/命令/日志路径）、下一步与风险；需要改代码就给 ```file:路径 片段。 【输出格式硬约束·无图】本轮所有产出只用文字、Markdown 表格和代码块表达。禁止使
- 结论要点：【玄圃｜算法研究负责人】 先复述目标：固定种子与数据，逐模块关闭跑对照，给出每个模块对指标的真实贡献与置信区间。开始前先看仓库里到底有哪个“现有模型”、哪些模块可关——不猜。 [[list:experiments]] [[shell:git -C D:\AmikaNG log --oneline -5]] [[shell:Get-ChildItem D:\AmikaNG\experiments -ErrorAction SilentlyContinue | Select-Object Name,Length]] [[shell:Select-String -Path D:\AmikaNG\experiments\*.py -Pattern "seed|module|ablation" -ErrorAction SilentlyContinue | Select-Object -First 30]]

## 2026-12-28 11:03:22 · T22-r2
- 接到的活：工具返回（调度器执行的真实结果）： ### list experiments _verify_replay_nested.py ab_compare.py ab_d.py ab_results.json academic/ act_limit_ab.py act_limit_ab_results.json act_limit_ab_tight_results.json capability_eva
- 结论要点：【玄圃｜算法研究负责人】 复述目标：固定种子 42，逐模块关闭跑对照，给出每个模块对指标（val loss / 冻结集命中）的真实贡献与置信区间。改动 ≤3 文件、新增 ≤400 行。 先证伪再动手：我还没看到「现有模型」的构建代码——消融必须关在真实的模块开关上（SwiGLU/GQA/dropout/滚动 ckpt 不算模型模块），不能凭模块名猜。先要两份文件： [[read:experiments/train_capability_router.py]] [[read:experiments/ab_compare.py]] 拿到后我会交付： 1. `experiments/ablation_modules.py`——种子 42，逐模块关闭（每个开关对应模型构建处的真实模块），基线+各关闭档各跑一次同数据；置信区间用 t319 同款方案（重复 2000 次的 bootstrap，冻结集指标）。 2. `experiments/ablation_modules_results.json`——各模块 Δmetric + CI。 3. 简短结论：哪些模块贡献 ≥ CI 上界（真起作用），哪些 ≤ 0（候选裁撤）。 风险预告：如果单次训练在本机 CPU 超过 240 秒，改走 `[[train:]]` 后台跑，逐档看日志再汇总，不会为了赶交付编数字。

## 2026-12-28 11:18:19 · meet-Kaggle 社区今日学习讨论（
- 接到的活：【内部会议】议题：Kaggle 社区今日学习讨论（2026-12-28）：比赛 forecasting-memory-usage（2030-12-31 截止）；notebook《Day 1a - From Prompt to 》114797 赞。定下今天学什么、改哪个文件 召集人：明枢 你是玄圃（算法研究负责人）。用不超过 220 字给：① 你的判断 ② 你愿意认领的具体动作（写完可以再用 [[t
- 结论要点：【玄圃｜算法研究负责人】 ① 判断：任务给出的三个事实（比赛 forecasting-memory-usage 截止 2030-12-31、notebook《Day 1a - From Prompt to 》114797 赞）资料里只有标题摘要，比赛规则、数据结构、notebook 正文我都未读过——先证伪再动手，不凭赞数定学习内容。「Day 1a」像系列教程首篇，学习价值在于其 prompt→预测的完整管线而非分数。今天该做的：把 notebook 与比赛数据拉到本地跑通，而非空读。 ② 认领动作：我今天拉取该 notebook（[[gh]]/Kaggle 通道）与比赛数据描述，跑通最小管线，产出复现笔记落盘 `docs/study/kaggle_forecasting_memory_day1a.md`，并把可复用点回填到我们语音基线评测思路。 [[task:复现 Kaggle notebook《Day 1a - From Prompt to》并产出学习笔记 | owner=xuanpu | mode=code | detail=拉取 notebook 与比赛 forecasting-memory-usage 数据说明，本地跑通最小管线，笔记落 docs/study/kaggle_forecasting_memory_day1a.md，只写可复现的命令与结果，不编分数]] [[d

