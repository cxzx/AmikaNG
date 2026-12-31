# T313 训练 seed 复现验证 · 诊断与最小修复方案

任务：落点 D:\AmikaRepos\AmikaQinglong\amika_ng\selfmodel\train.py（含 seed=20261220）。
验收：同一 seed 两次跑 loss 曲线一致；检查点可加载续训；产出 docs/train_seed_repro.md 附两次日志路径。
复现命令：python -m amika_ng.selfmodel.train --steps 50 --seed 20261220（跑两次，diff loss 曲线）。

## 一、背景与状态

代码落地连续 3 次审核驳回（最近一次：墨岩 REJECT，主席团投票 APPROVE 2 / REJECT 1，
按驳回意见回滚），自动降级为诊断方案。本轮不改源码，只交根因、证据、最小修复方案与验证步骤。

## 二、根因分析（逐条对应驳回意见）

| # | 驳回点 | 根因 | 修复 |
|---|---|---|---|
| 1 | run_once 声称独立临时 cwd，实际以青龙仓库为 cwd，检查点路径与真实产物路径不一致、可能越权写入 data/runtime | 脚本未真正 chdir 到临时目录，产物路径仍按仓库相对路径拼接 | run_once 内 tempfile.TemporaryDirectory + os.chdir（try/finally 还原），产物路径以 tmp 为基准绝对化 |
| 2 | np.allclose 未禁用相对容差，不能保证逐数组精确一致 | 默认 rtol=1e-05 放行微小偏差 | 比对改 np.allclose(a, b, rtol=0, atol=0)，shape 不一致直接 FAIL |
| 3 | 曲线长度/数值不一致时 curve_consistent 未显式置 False | 分支遗漏赋值，标志位残留 | 初始化 False，仅当非空 + 等长 + 逐点差 ≤1e-6 才置 True；空曲线一律 FAIL（团队既定口径） |
| 4 | 无测试 | 只交了驱动脚本 | 补 tests/test_train_seed_repro.py，覆盖 parse_loss_line、npz 逐数组比对、退出码处理 |

## 三、证据

- 驳回原文：墨岩 REJECT「语法可解析，但无测试；run_once 声称使用独立临时 cwd 却实际以青龙仓库为 cwd，
  导致检查点路径与真实产物路径不一致、可能越权写入 data/runtime；np.allclose 未禁用相对容差，
  不能保证逐数组精确一致；曲线长度/数值不一致时 curve_consistent 未显式置 fa」。
- train.py 头部快照：DEFAULT_TRAIN 含 "steps": 500、"seed": 20261220、"log_every": 25、
  "val_ratio": 0.08，CLI 参数可覆盖（--steps 50 --seed 20261220 合法）。
- 待核实：train.py 日志 loss 行的具体格式（loss=1.2 与 loss: 1.2e-3 两种变体历史上都出现过），
  需真实跑一次 50 步抽样确认后再定解析正则。

## 四、最小修复方案（评审通过后按 T313-r2 交付）

改动文件共 3 个（符合 ≤3 上限）：
1. scripts/train_seed_repro.py —— 驱动脚本（修复版）
2. tests/test_train_seed_repro.py —— 行为级测试
3. docs/train_seed_repro.md —— 对比报告（数字全部来自真实日志，未跑完的字段如实标「未验证·待执行」）

脚本要点：
- 两次运行各自在独立 TemporaryDirectory 作为 cwd 执行
  python -m amika_ng.selfmodel.train --steps 50 --seed 20261220，互不污染，结束后还原 cwd；
- 退出码非 0 直接 FAIL；
- loss 曲线解析：正则同时匹配 loss=1.2 与 loss: 1.2e-3（含科学计数法）；
  空曲线、长度不等、逐点差 >1e-6 均判 FAIL；
- 检查点 model.npz 用 np.load 逐数组比对 shape + allclose(rtol=0, atol=0)；
  meta.json / tokenizer.json 存在性校验；
- 续训验证：先探测 --help 是否支持 resume 参数，支持才验证，不支持如实记录为受限项，不伪造结论。

测试要点（不跑真训练）：
- parse_loss_line("loss=1.2") == 1.2；parse_loss_line("loss: 1.2e-3") == 0.0012；
  空行 / 无 loss 行 → None；
- npz 比对函数：同数组同值 → True；多一个数组或 shape 不符 → False；
  数值差 1e-7（rtol=0 下）→ False；
- 子进程退出码非 0 → 结果 FAIL。

## 五、验证步骤

在 D:\AmikaRepos\AmikaQinglong 下：
1. "C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe" -m pytest tests/test_train_seed_repro.py -q
2. python scripts/train_seed_repro.py
   → 产物：artifacts/train_seed_repro/run1.log、run2.log、result.json
3. docs/train_seed_repro.md 回填：两次 loss 序列、curve_consistent、ckpt_identical、
   resume 支持情况，附两条日志绝对路径。

## 六、风险

- 本机 CPU 50 步耗时未实测（推断分钟级）；超 240 秒走 train 通道后台跑。
- 日志行格式与正则不符时，先以 run1 真实日志抽样修正解析，不得闭门定正则。

## 七、验收断言对照

- 产物文件真实落盘、非 0 字节：3 个文件块 ✅（评审通过后交付）
- 无第三方源码片段与许可证头：全为原创 ✅
- 改动文件数 = 3 ≤ 3 ✅；新增代码 ≤ 400 行 ✅
- 不改与本任务无关文件 ✅（不触碰 data/、runtime/、.git/）
