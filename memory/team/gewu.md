# 格物 的长期记忆

（岗位：科研负责人（Research Lead）；本文件由调度器自动累积）

## 2026-12-28 09:11:00 · 7-r1
- 接到的活：【任务 7｜优先级 P1】语料清洗与指令过滤两个模块落地 细节：按研读文档的方法自研实现（clean-room，不抄资料代码）：amika_ng/corpus_clean.py（去重、乱码/替换符、代理对清洗、长度与语言比过滤、脏样本统计落盘）与 instruction_filter.py（指令对质量打分：任务清晰度、答案可核、长度比、重复度阈值），并接进 collect_train_pairs，
- 结论要点：【格物｜科研负责人（Research Lead）】 先定位 collect_train_pairs 的现有实现，再决定两个模块怎么接进去。 [[grep:collect_train_pairs]] [[list:amika_ng]]

## 2026-12-28 10:15:50 · standup
- 接到的活：今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 ③ 接下来 24 小时要做什么。不超过 200 字。
- 结论要点：【格物｜科研负责人（Research Lead）】 ① 上轮接任务7，启动定位 collect_train_pairs 以接入清洗/过滤；仅见检索动作，corpus_clean.py、instruction_filter.py 落盘未确认，不报路径。 ② 卡点：定位结果与现有接口未拿到，接入点未验证。 ③ 24h：完成两模块 clean-room 实现与接入，跑 pytest 及小样本复现，落盘脏样本统计并附命令与偏差数字。

## 2026-12-28 11:04:45 · 7-r1
- 接到的活：【任务 7｜优先级 P1】语料清洗与指令过滤两个模块落地 细节：按研读文档的方法自研实现（clean-room，不抄资料代码）：amika_ng/corpus_clean.py（去重、乱码/替换符、代理对清洗、长度与语言比过滤、脏样本统计落盘）与 instruction_filter.py（指令对质量打分：任务清晰度、答案可核、长度比、重复度阈值），并接进 collect_train_pairs，
- 结论要点：【格物｜科研负责人（Research Lead）】先定位 collect_train_pairs 的现有接口，再交付。 [[grep:collect_train_pairs]] [[grep:def collect_train_pairs|def .*clean|def .*filter]]

## 2026-12-28 11:31:34 · 7-r1
- 接到的活：【任务 7｜优先级 P1】语料清洗与指令过滤两个模块落地 细节：按研读文档的方法自研实现（clean-room，不抄资料代码）：amika_ng/corpus_clean.py（去重、乱码/替换符、代理对清洗、长度与语言比过滤、脏样本统计落盘）与 instruction_filter.py（指令对质量打分：任务清晰度、答案可核、长度比、重复度阈值），并接进 collect_train_pairs，
- 结论要点：[[list:amika_ng]] [[grep:collect_train_pairs]] [[shell:Get-Content amika_ng\collect_train_pairs.py -TotalCount 60]]

