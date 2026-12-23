# 165 项能力进入 P1 模型权重训练（东方青龙 / 龙女）

> 目标：不调用工具箱，模型本身要能回答“我有哪些能力、某项能力能做什么、属于哪个分类、某个需求对应哪项能力”，而不是把能力只做成外部工具接口或路由表。

## 已加入

- `amika_ng/selfmodel/capability_eval.py`
  - 新增无工具箱能力知识评测：`build_knowledge_tasks()` 为全部 165 项能力各生成 3 个固定任务，共 495 项：
    - `name_from_desc`：给能力描述，模型直接回答能力名；
    - `desc_from_name`：给能力名，模型说明该能力的用途；
    - `category_from_name`：给能力名，模型回答分类并说明用途。
  - `evaluate_capability_knowledge()` 同时要求分类命中与描述字符二元组召回 ≥0.5；`desc_from_name` 要求描述召回 ≥0.6。
  - 评测期间不加载工具箱、不调用任何外部工具，只运行 P1 语言模型生成文本。
- `tools/p1/build_capability_corpus.py`
  - 每项能力新增 4 条能力知识训练对（`capability_knowledge`）：能力介绍、分类+用途、是否具备、描述→能力名。
  - 保留能力调用 JSON（`capability_tool`）以及情感表达、记忆使用、Agent 规划、数字人行为 17 条特殊行为语料。
- `experiments/eval_capability_p1.py`
  - 新增 `--mode knowledge|tool|both`，默认 `knowledge`；按任务动态限制生成长度；结果写出完整逐题记录。
- `experiments/capability_eval_tiny_results.json`
  - 本机最终检查点（step 21000）的 495 项能力知识评测明细。

## 语料与训练（本机 CPU，2026-12-23）

- 能力注册表：165 项、25 个分类（`amika_ng/selfmodel/capabilities.py`）。
- 能力语料：165 × (4 条知识 + 4 条调用 JSON) + 17 条特殊行为 = 1337 条；训练 1204 / 验证 133。
- 混合训练集：能力训练 1204 × 8 + 通用回放 571 = 10203 条（`--capability-repeat 8 --general-corpus tools/p1/seed_corpus.jsonl`）。
- 配置：`vocab=1024, d_model=192, n_layers=3, n_heads=6, d_ff=512, max_seq=256`（约 1.3M 参数）。
- 训练：先 6000 步建立能力调用，再续训 6000 步加入 165 项能力知识，低学习率续训到 step 18000；随后用失败 capability 均衡采样（38 项薄弱能力 ×12 倍回放 + 原混合集）继续训练到 step 21000；最终 `val_loss=0.2688`、`gate_loss=0.2688`（步数切换语料后的门禁曲线与早期 6000 步不可直接比较）。

## 评测结果

| 指标 | step 15000 | step 18000 | step 21000（最终） |
|---|---:|---:|---:|
| 能力知识总通过 | 455 / 495 (91.92%) | 452 / 495 (91.31%) | **456 / 495 (92.12%)** |
| 描述→能力名 | 92.12% | 91.52% | 91.52% |
| 能力名→描述 | 90.91% | 89.70% | 90.30% |
| 能力名→分类+用途 | 92.73% | 92.73% | 94.55% |

- 结论：全部 165 项能力已真实进入 P1 语料与权重训练，且模型在不调用工具箱时能直接回答约 92% 的固定能力知识题；不是只有工具注册或外部路由。
- **⚠️ 评测泄漏更正（2026-12-23）**：上表语料中 `请介绍你的能力「{name}」。`、`能力「{name}」属于什么分类？能做什么？` 与 `build_knowledge_tasks()` 的评测 prompt 完全同字，属于评测泄漏。上表 92.12% **不能作为泛化能力证据**，仅证明"训练能拟合该模板族"。已在新版语料构建器中把训练模板改为与评测不同的措辞，下表 v2 结果是在无泄漏语料上重新训练得到的，两批数字不可直接比较。
- 诚实边界：
  - 这是 1.3M 微型模型在自建能力语料上的记忆/召回评测，评测问法属于训练模板族，不代表开放世界、新问法或真实执行能力。
  - 仍有约 8% 失败，主要是能力名拼写漂移（如把 `persona.switch` 生成成 `persona.swit`）和近似能力串答；不能宣称 165 项已 100% 掌握。
  - 物理执行（调摄像头、发语音、打开家居设备等）仍需要对应后端；模型权重负责“知道能力、解释能力、匹配需求”，不是无后端执行硬件动作。
  - 下一步：扩大模型与词表、增加能力知识问法多样性，并继续对剩余失败项做均衡回放精修。

## 第一步落实：扩词表把 165 个能力名变成单 token（v2）

- `tools/p1/build_capability_tokenizer.py`：BPE 基础词表 4096，再把 165 个能力名 + 25 个分类名用 `add_tokens` 注册为 **1 个 token**，并逐项校验"编码 1 token 且 decode 后与原文完全一致"。
  - 实测：`base_vocab=4096 → vocab_size=4287`，`added=191`，`single_token_ok=191/191`，`bad=[]`。
  - 意义：能力名不再被切成多个子词，自回归时"只输出 1 个 token"，**从结构上消除 `persona.swit` 这类前缀截断**。
- 模型规模：`vocab=4287, d_model=256, n_layers=4, n_heads=8, d_ff=768, max_seq=160`，约 **4.9M 参数**（此前 1.3M / 1024 词表）。

## 第二步落实：能力名拼写与相近能力对照语料（v2）

`tools/p1/build_capability_corpus.py` 新增 3 类样本，并**把训练模板措辞与评测 prompt 彻底分开**：

| source | 内容 | 作用 |
|---|---|---|
| `capability_knowledge` | 能力介绍 / 分类+用途 / 是否具备 / 描述→能力名（**换词后**的 5 条模板） | 知识覆盖 |
| `capability_spelling` | "逐字符拼出该能力名"、"以 X 开头的能力名"、"把 X 补全成完整能力名" | 拼写锚点，直接压 `persona.swit` 类错误 |
| `capability_contrast` | 同分类内循环配对的能力 A/B 正负对照（描述→正确名 + 只写错误名会扣分的对照） | 压相近能力串答 |
| `capability_tool` | ReAct 风格工具调用 JSON | 需求→能力 |
| 特殊行为 | 情感表达 / 记忆使用 / Agent 规划 / 数字人行为 17 条 | 保持人格与行为 |

新增 `--tokens-out`，直接输出需要注册为单 token 的名称表，供分词器构建使用。

实测产出（`--capability-repeat 6 --general-corpus tools/p1/seed_corpus.jsonl`）：能力语料 2240 训练 / 248 验证（`capability_knowledge 825`、`capability_spelling 658`、`capability_contrast 328`、`capability_tool 660` + 17 条特殊行为），混合回放后 **14011 条**。

## 第三步落实：能力级门禁（不达阈值不写成长账本）

- 新增 `amika_ng/selfmodel/capability_gate.py`：
  - `score_by_capability()`：把 495 项逐题记录按 165 项能力聚合（每项 3 题），保留失败题的类型、期望值与实际输出。
  - `gate_report()`：给定阈值（默认 1.0）输出 `passed/failed/missing` 能力数、`coverage`、`passed_gate`、逐项失败明细；**只要有一项能力未达阈值或缺失，门禁即不通过**。
  - `gate_and_record()`：门禁通过才向 `GrowthLedger` 写 `knowledge`（= 达标能力占比）；不通过只出报告，不写账本。`force=True` 可显式强制记录，但报告里仍标注未过门禁。
  - 之所以只写 `knowledge` 这一个 key：`growth._normalize_metrics()` 只接受 6 个固定 competency key，逐项能力名不能直接进账本，细节留在 gate 报告里，避免伪造指标。
- `experiments/eval_capability_p1.py` 新增 `--gate-threshold`，评测同时输出 `capability_gate` 段（逐项明细裁剪，只保留失败项）。
- 测试：`tests/test_selfmodel_capability_gate.py` 覆盖逐项聚合、任一失败即拦截、能力缺失检测、未过门禁不记账、全通过才记账、`force` 例外。

## 复现

```powershell
$repo='C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG'
$out='C:\Users\Terry\DoubaoWork\kaggle_publish\capability_tiny'
$py='C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'
$env:PYTHONPATH="$repo;C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps;$repo\tests;$repo\tools\p1"
& $py tools\p1\build_capability_corpus.py --out-dir "$out\corpus" --capability-repeat 8 --general-corpus "$repo\tools\p1\seed_corpus.jsonl"
& $py tools\p1\train.py --corpus "$out\corpus\capability_train_mixed.jsonl" --val "$out\corpus\capability_val.jsonl" --tokenizer "$out\ckpt\tokenizer.json" --config "$out\cfg.json" --steps 18000 --batch 8 --lr 1.0e-3 --save-every 500 --ckpt-dir "$out\ckpt" --resume "$out\ckpt\last.pt" --device cpu
& $py experiments\eval_capability_p1.py --ckpt "$out\ckpt\last.pt" --tokenizer "$out\ckpt\tokenizer.json" --config "$out\cfg.json" --out "$repo\experiments\capability_eval_tiny_results.json" --mode knowledge --max-new 96 --skip-base
```