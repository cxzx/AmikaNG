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
- 诚实边界：
  - 这是 1.3M 微型模型在自建能力语料上的记忆/召回评测，评测问法属于训练模板族，不代表开放世界、新问法或真实执行能力。
  - 仍有约 8% 失败，主要是能力名拼写漂移（如把 `persona.switch` 生成成 `persona.swit`）和近似能力串答；不能宣称 165 项已 100% 掌握。
  - 物理执行（调摄像头、发语音、打开家居设备等）仍需要对应后端；模型权重负责“知道能力、解释能力、匹配需求”，不是无后端执行硬件动作。
  - 下一步：扩大模型与词表、增加能力知识问法多样性，并继续对剩余失败项做均衡回放精修。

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