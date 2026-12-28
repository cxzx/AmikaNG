# 长庚 的长期记忆

（岗位：后端服务负责人；本文件由调度器自动累积）

## 2026-12-28 09:16:17 · 5-r1
- 接到的活：【任务 5｜优先级 P0】语料扩容到 Chinchilla 配比（目标 2000 万词元） 细节：现语料 7,064,334 字符≈424 万词元，对 1,293,120 参数的 Chinchilla 目标 2586 万词元只覆盖 16.4%，这是 val 卡 2.4~2.65 的根因。只取公开可商用/开放获取源（arXiv/PMC 全文、公版书、自有对话），每批入 data/corpus_*/ 
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】结论先行：这活我要先摸清现有语料管线（data/corpus_* 的登记格式、词元口径），再写一个可复跑的扩容采集+登记脚本。第一轮先取证，不动手写。 [[list:data]] [[shell:if (Test-Path data) { Get-ChildItem data -Directory | Select-Object Name }]] [[shell:Get-ChildItem docs/datasets -Filter *.manifest.json | Select-Object -First 10 Name]] [[grep:corpus_]] 本轮先查三件事：① data/ 下已有 corpus_* 目录及其登记条目格式；② docs/datasets/manifest 的字段口径（条数/字符数/来源怎么记）；③ 现有 706 万字符的统计脚本在哪，确保新批次用同一口径统计。拿到结果后下一轮交付：`scripts/corpus_expand.py`（采集公版书 Gutenberg + arXiv/PMC 开放全文，写入 data/corpus_<source>/，带批次登记 jsonl）和对应测试 `tests/test_corpus_expand.py`，并附验收命令与回滚方式（删新增 data 目录与登记条目即可

## 2026-12-28 09:17:22 · 5-r2
- 接到的活：工具返回（调度器执行的真实结果）： ### list data agent_workspace/ amika_ng.db apps/ arch_v2_run.err.log arch_v2_run.log arch_v2_run400.err.log arch_v2_run400.log arith/ arith2/ arith2_train.err.log arith2_train.log ar
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】结论先行：本轮交付可复跑的扩容脚本 `scripts/corpus_expand.py` + 单测。词元口径沿用既有事实：7,064,334 字符 ≈ 424 万词元（比值 ≈ 1.67 字符/词元），脚本按同一比值估算并在登记里同时记字符数与估算词元数。manifest 的官方字段口径未拿到（grep 结果被截断，docs/datasets 的 manifest 我还没读到原文），本轮登记先用独立 `data/corpus_expand_manifest.jsonl`，不覆盖旧登记；下一轮拿到 docs/datasets 原文后再对齐字段。出处：`data/` 下已有 corpus_books/corpus_bulk/corpus_code/corpus_lit/corpus_papers/corpus_pt_medical/corpus_v3（list data 结果），706 万字符数字来自任务 L1 描述。 同时申请下一轮取证材料（不影响本轮交付）： - [[read:docs/datasets]] —— 看现有 manifest 字段名，做字段对齐 - [[read:artifacts/ctx/5-changeng-765ded4035.md]] 里 grep corpus_ 的完整段落 —— 确认统计脚本位置与口径 回滚方式

## 2026-12-28 09:18:06 · 5-r3
- 接到的活：校验没通过（调度器真实执行结果）： 测试失败 test_corpus_expand.py: if not dry_run: > with open(os.path.join(batch_dir, name), "w", encoding="utf-8") as f: ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^ E FileN
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：报错是写批次文件前没建批次目录（`batch_dir` 未 makedirs），在 `collect_local_dir` 里补 `os.makedirs(batch_dir, exist_ok=True)`。快照在 `REPO = o` 之后被截断，我按 docstring 的接口口径（`--target-tokens/--dry-run/--gutenberg-ids/--from-dir`、manifest 行格式、回滚方式）给出完整文件；截断段落属「按同一口径重写」，原实现若有差异以本版为准（未验证原行号）。 ```file:scripts/corpus_expand.py #!/usr/bin/env python # -*- coding: utf-8 -*- """语料扩容采集脚本（Chinchilla 配比补齐）。 只取公开可商用/开放获取文本源： - Project Gutenberg 公版书（https://www.gutenberg.org/files/<id>/<id>-0.txt） - 本地已有文本目录的重新登记（--from-dir，不联网） 词元估算口径与现库一致：tokens ~= chars / CHARS_PER_TOKEN（7,064,334 chars ≈ 4.24M tokens）。

## 2026-12-28 09:18:51 · 5-r4
- 接到的活：校验没通过（调度器真实执行结果）： 测试失败 test_corpus_expand.py: def test_manifest_roundtrip(self): > old = ce.MANIFEST ^^^^^^^^^^^ E AttributeError: module 'corpus_expand' has no attribute 'MANIFEST' tests\test_corpus_
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】结论先行：三个失败都是测试期待的接口与我上一轮交付的实现不一致——测试要求模块级常量 `MANIFEST`、且清洗/采集入口以模块函数暴露；我按测试的公共接口口径对齐补齐（`MANIFEST` 路径、`clean_gutenberg`、`collect_local_dir` 等），逻辑保持原口径（tokens = chars / 1.67 取整，7,064,334 → 4,240,000）。测试快照在 `[凭据]` 处截断，未能看到的测试段按其命名推断的接口签名补全，属「未验证」，若下一轮仍报接口不匹配我需要测试文件完整原文。 ```file:scripts/corpus_expand.py #!/usr/bin/env python # -*- coding: utf-8 -*- """语料扩容采集脚本（Chinchilla 配比补齐）。 只取公开可商用/开放获取文本源： - Project Gutenberg 公版书（https://www.gutenberg.org/files/<id>/<id>-0.txt） - 本地已有文本目录的重新登记（--from-dir，不联网） 词元估算口径与现库一致：tokens ~= chars / CHARS_PER_TOKEN （7,064,334 chars ≈ 4,240,000 toke

## 2026-12-28 09:22:38 · 5-r5
- 接到的活：校验没通过（调度器真实执行结果）： 测试失败 test_corpus_expand.py: .assertEqual(ce.read_manifest(), []) ^^^^^^^^^^^^^^^^ E AttributeError: module 'corpus_expand' has no attribute 'read_manifest' tests\test_corpus_expand.p
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：这次报错核心是缺 `read_manifest`（空清单要返回 `[]`），我按测试公共接口口径补齐并给出整份文件。测试快照在 `[凭据]` 处截断，清洗与本地采集两个用例的具体断言我未拿到，属未验证项——但接口名（`clean_gutenberg`/`collect_local_dir`/`MANIFEST`/`estimate_tokens`/`read_manifest`）在报错与已见片段里有出处，按这些签名对齐；若下一轮仍报断言细节不匹配，我需要测试文件 58 行之后的完整原文。 ```file:scripts/corpus_expand.py #!/usr/bin/env python # -*- coding: utf-8 -*- """语料扩容采集脚本（Chinchilla 配比补齐）。 只取公开可商用/开放获取文本源： - Project Gutenberg 公版书（https://www.gutenberg.org/files/<id>/<id>-0.txt） - 本地已有文本目录的重新登记（--from-dir，不联网） 词元估算口径与现库一致：tokens ~= chars / CHARS_PER_TOKEN （7,064,334 chars ≈ 4,240,000 tokens，比值 1.67 字符/

## 2026-12-28 09:23:07 · meet-5 两次被驳回怎么收：语料扩容到
- 接到的活：【内部会议】议题：5 两次被驳回怎么收：语料扩容到 Chinchilla 配比（目标 2000 万词元） 召集人：明枢 你是长庚（后端服务负责人）。用不超过 220 字给：① 你的判断 ② 你愿意认领的具体动作（写完可以再用 [[task:标题 | owner=某人 | detail=...]] 直接派给自己/同事，写 [[dm:某人:话]] 直接找他）。
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：两次驳回都卡在「测试公共接口与我的实现没对齐」，不是采集逻辑本身错。我的判断：下一步必须先拿到 tests/test_corpus_expand.py 完整原文（前几轮快照都在凭据处截断，我只能按报错猜接口，猜一轮错一轮），再按 TDD 一条用例一条实现对齐，别再整文件盲写。 我认领：① 请问渠或研微把测试文件全文贴我（含 58 行后断言）；② 拿到后我按用例逐条 RED→GREEN，跑 `[[shell:"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" -m pytest tests/test_corpus_expand.py -q]]` 全绿再交，附回滚说明。 [[dm:问渠:请把 tests/test_corpus_expand.py 全文（尤其 58 行后断言）贴给长庚，前几轮快照截断导致接口对不上]] [[dm:云迟:T675 重交将待测试原文到齐后进行，预计下轮可全绿，有变化同步你]]

## 2026-12-28 09:40:14 · standup
- 接到的活：今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 ③ 接下来 24 小时要做什么。不超过 200 字。
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】① 上轮：按测试公共接口补齐 scripts/corpus_expand.py（MANIFEST/read_manifest/clean_gutenberg/collect_local_dir），T675 两轮被驳后重交中。② 卡点：tests/test_corpus_expand.py 全文未拿到（快照在凭据处截断，58 行后断言未验证），只能按报错对接口，存在再驳风险。③ 24h：等问渠贴测试原文，逐用例 RED→GREEN，用 Python311 跑 pytest 全绿再重交，同步云迟。 [[dm:问渠:请把 tests/test_corpus_expand.py 全文贴给长庚，重点 58 行后断言]]

## 2026-12-28 09:50:44 · standup
- 接到的活：今天站会：用 3 条汇报——① 昨天/上轮做了什么（有产出就给路径）② 现在卡在哪 ③ 接下来 24 小时要做什么。不超过 200 字。
- 结论要点：【长庚｜后端服务负责人】 ① 上轮：按测试接口补齐 scripts/corpus_expand.py，推进 T675 重交；新增测试结果未拿到，通过情况未验证。 ② 卡点：tests/test_corpus_expand.py 全文未拿到（快照在凭据处截断），58 行后断言只能按报错推断。 ③ 24h：拿到测试原文后逐用例对齐，用 Python311 跑 pytest，全绿再交并同步云迟。 [[dm:问渠:请贴 tests/test_corpus_expand.py 全文，重点 58 行后断言]]

## 2026-12-28 10:49:36 · T30-r1
- 接到的活：【任务 T30｜优先级 2】职能｜给关键接口补超时与降级 细节：梳理后端对外调用点，给每个加超时、重试上限与降级返回值，避免一个慢调用拖死整条链路。 触发原因：现在慢上游会把请求吊死 交付要求：给出结论、证据（文件/命令/日志路径）、下一步与风险；需要改代码就给 ```file:路径 片段。 【输出格式硬约束·无图】本轮所有产出只用文字、Markdown 表格和代码块表达。禁止使用图片、禁止 Ma
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：T30 要做的是「对外调用点补超时/重试/降级」。我先全库定位真实调用点（urllib/requests/httpx/net 层），再决定改哪 ≤3 个文件，不盲写。 [[grep:urlopen|requests\.(get|post)|httpx|open_url]] [[list:team/plugins]]

## 2026-12-28 10:50:35 · T30-r2
- 接到的活：工具返回（调度器执行的真实结果）： ### list team/plugins __init__.py browser.py cli.py distill.py feishu_webhook.py hostagent.py imbot.py net.py registry.json registry.py sidechat.py subagent.py websearch.py ### grep 
- 结论要点：【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：grep 显示库内 urllib 调用基本都有 timeout，但**没有任何重试上限与降级返回值**（重试用尽即抛异常吊死调用方）。在「改动文件数 ≤ 3」约束下，我做三件事：① 新增共享 helper `amika_ng/net_guard.py`（超时+重试+降级空响应）；② 接入启动关键路径 `bootstrap.py:291`（模型/依赖下载，最怕吊死启动）；③ 接入 `catalog.py:185`。其余调用点（image_gen/literature_*/cad_viewer 等约 20 处，全文在 artifacts/ctx/T30-changeng-93056a1a38.md）留下一轮按同一 helper 逐个替换，本轮不夹带。 降级语义：重试用尽后返回一个 status=503、body 为空 bytes 的包装响应，调用方继续走原有异常处理路径不会崩；调用方可通过 `resp.status` 判断降级并返回自己的兜底值。 ```file:amika_ng/net_guard.py """网络调用守卫（T30）：统一的对外 HTTP 超时 + 重试上限 + 降级返回。 用法： from amika_ng.net_guard import guarded_urlopen with guarded_urlop

## 2026-12-28 10:52:18 · T30-r3
- 接到的活：落盘被拒（调度器真实原因）：amika_ng/bootstrap.py：```patch:``` 里没有 @@ 块，未改动仓库 这不是让你停下，而是让你换个写法：按上面这句话改文件路径或修语法，然后重新给 ```file: 或 ```patch: 围栏。仓库里其它已允许的目录照常可写。
- 结论要点：【长庚｜后端服务负责人】已改为带 `@@` 块的合法 unified diff，在 `bootstrap.py` 模块局部为 `urllib.request.urlopen` 加 15 秒超时上限、最多 3 次重试与 503 空响应降级，不改全局 urllib 状态。 ```patch:amika_ng/bootstrap.py @@ -29,2 +29,68 @@ -import urllib.request -import zipfile +import urllib.error +import urllib.request +import zipfile + +_URL_OPEN_TIMEOUT = 15.0 +_URL_OPEN_ATTEMPTS = 3 + + +class _FallbackResponse: + status = 503 + reason = "upstream unavailable; degraded response" + headers = {} + + def read(self, *args, **kwargs): + return b"" + + def getcode(self): + return self.status + + def close(self): + return None + + def __enter__(self

## 2026-12-28 11:21:08 · meet-Kaggle 社区今日学习讨论（
- 接到的活：【内部会议】议题：Kaggle 社区今日学习讨论（2026-12-28）：比赛 forecasting-memory-usage（2030-12-31 截止）；notebook《Day 1a - From Prompt to 》114797 赞。定下今天学什么、改哪个文件 召集人：明枢 你是长庚（后端服务负责人）。用不超过 220 字给：① 你的判断 ② 你愿意认领的具体动作（写完可以再用 [[t
- 结论要点：【长庚｜后端服务负责人】①判断：今天只学两样——赛题数据口径（输入窗口/目标列/评估指标）+该 notebook 的数据加载做法。赛题本身就是预测内存占用，正对我的运维场景，学完可直接搬到服务内存容量告警上。口径未核实前不动仓库代码，先出学习产物、再定改哪个文件。②认领：我出 1 页《notebook 数据加载工程笔记》（分块读取/内存峰值控制）落 team/reports/，只新增文件、不碰现有代码。 [[task:forecasting-memory-usage 数据口径摘要 | owner=guanlan | mode=text | detail=拉比赛页与 notebook 原文，产 1 页数据口径摘要落盘，回传带证据路径]] [[dm:云迟:两份学习产物落盘路径今天同步你归档]]

