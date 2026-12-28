# 长庚 公开的结论摘要（只读参考，不含任务原文）

## 2026-12-28 09:16:17 · 5-r1
- 【长庚｜后端服务负责人·运维与发布·语音链路】结论先行：这活我要先摸清现有语料管线（data/corpus_* 的登记格式、词元口径），再写一个可复跑的扩容采集+登记脚本。第一轮先取证，不动手写。 [[list:data]] [[shell:if (Test-Path data) { Get-ChildItem data -Directory | Select-Object Name }]] [[shell:Get-ChildItem docs/datasets -Filte

## 2026-12-28 09:17:22 · 5-r2
- 【长庚｜后端服务负责人·运维与发布·语音链路】结论先行：本轮交付可复跑的扩容脚本 `scripts/corpus_expand.py` + 单测。词元口径沿用既有事实：7,064,334 字符 ≈ 424 万词元（比值 ≈ 1.67 字符/词元），脚本按同一比值估算并在登记里同时记字符数与估算词元数。manifest 的官方字段口径未拿到（grep 结果被截断，docs/datasets 的 manifest 我还没读到原文），本轮登记先用独立 `data/corpus_ex

## 2026-12-28 09:18:06 · 5-r3
- 【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：报错是写批次文件前没建批次目录（`batch_dir` 未 makedirs），在 `collect_local_dir` 里补 `os.makedirs(batch_dir, exist_ok=True)`。快照在 `REPO = o` 之后被截断，我按 docstring 的接口口径（`--target-tokens/--dry-run/--gutenberg-ids/--from-dir`、manifest 行格

## 2026-12-28 09:18:51 · 5-r4
- 【长庚｜后端服务负责人·运维与发布·语音链路】结论先行：三个失败都是测试期待的接口与我上一轮交付的实现不一致——测试要求模块级常量 `MANIFEST`、且清洗/采集入口以模块函数暴露；我按测试的公共接口口径对齐补齐（`MANIFEST` 路径、`clean_gutenberg`、`collect_local_dir` 等），逻辑保持原口径（tokens = chars / 1.67 取整，7,064,334 → 4,240,000）。测试快照在 `[凭据]` 处截断，未能看

## 2026-12-28 09:22:38 · 5-r5
- 【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：这次报错核心是缺 `read_manifest`（空清单要返回 `[]`），我按测试公共接口口径补齐并给出整份文件。测试快照在 `[凭据]` 处截断，清洗与本地采集两个用例的具体断言我未拿到，属未验证项——但接口名（`clean_gutenberg`/`collect_local_dir`/`MANIFEST`/`estimate_tokens`/`read_manifest`）在报错与已见片段里有出处，按这些签名对齐

## 2026-12-28 09:23:07 · meet-5 两次被驳回怎么收：语料扩容到
- 【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：两次驳回都卡在「测试公共接口与我的实现没对齐」，不是采集逻辑本身错。我的判断：下一步必须先拿到 tests/test_corpus_expand.py 完整原文（前几轮快照都在凭据处截断，我只能按报错猜接口，猜一轮错一轮），再按 TDD 一条用例一条实现对齐，别再整文件盲写。 我认领：① 请问渠或研微把测试文件全文贴我（含 58 行后断言）；② 拿到后我按用例逐条 RED→GREEN，跑 `[[shell:"C:\Us

## 2026-12-28 09:40:14 · standup
- 【长庚｜后端服务负责人·运维与发布·语音链路】① 上轮：按测试公共接口补齐 scripts/corpus_expand.py（MANIFEST/read_manifest/clean_gutenberg/collect_local_dir），T675 两轮被驳后重交中。② 卡点：tests/test_corpus_expand.py 全文未拿到（快照在凭据处截断，58 行后断言未验证），只能按报错对接口，存在再驳风险。③ 24h：等问渠贴测试原文，逐用例 RED→GREEN，

## 2026-12-28 09:50:44 · standup
- 【长庚｜后端服务负责人】 ① 上轮：按测试接口补齐 scripts/corpus_expand.py，推进 T675 重交；新增测试结果未拿到，通过情况未验证。 ② 卡点：tests/test_corpus_expand.py 全文未拿到（快照在凭据处截断），58 行后断言只能按报错推断。 ③ 24h：拿到测试原文后逐用例对齐，用 Python311 跑 pytest，全绿再交并同步云迟。 [[dm:问渠:请贴 tests/test_corpus_expand.py 全文，重

## 2026-12-28 10:49:36 · T30-r1
- 【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：T30 要做的是「对外调用点补超时/重试/降级」。我先全库定位真实调用点（urllib/requests/httpx/net 层），再决定改哪 ≤3 个文件，不盲写。 [[grep:urlopen|requests\.(get|post)|httpx|open_url]] [[list:team/plugins]]

## 2026-12-28 10:50:35 · T30-r2
- 【长庚｜后端服务负责人·运维与发布·语音链路】 结论先行：grep 显示库内 urllib 调用基本都有 timeout，但**没有任何重试上限与降级返回值**（重试用尽即抛异常吊死调用方）。在「改动文件数 ≤ 3」约束下，我做三件事：① 新增共享 helper `amika_ng/net_guard.py`（超时+重试+降级空响应）；② 接入启动关键路径 `bootstrap.py:291`（模型/依赖下载，最怕吊死启动）；③ 接入 `catalog.py:185`。其余调

## 2026-12-28 10:52:18 · T30-r3
- 【长庚｜后端服务负责人】已改为带 `@@` 块的合法 unified diff，在 `bootstrap.py` 模块局部为 `urllib.request.urlopen` 加 15 秒超时上限、最多 3 次重试与 503 空响应降级，不改全局 urllib 状态。 ```patch:amika_ng/bootstrap.py @@ -29,2 +29,68 @@ -import urllib.request -import zipfile +import urllib.e

## 2026-12-28 11:21:08 · meet-Kaggle 社区今日学习讨论（
- 【长庚｜后端服务负责人】①判断：今天只学两样——赛题数据口径（输入窗口/目标列/评估指标）+该 notebook 的数据加载做法。赛题本身就是预测内存占用，正对我的运维场景，学完可直接搬到服务内存容量告警上。口径未核实前不动仓库代码，先出学习产物、再定改哪个文件。②认领：我出 1 页《notebook 数据加载工程笔记》（分块读取/内存峰值控制）落 team/reports/，只新增文件、不碰现有代码。 [[task:forecasting-memory-usage 数据口径

