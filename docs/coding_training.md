# 编程训练与微评测（东方青龙 / 龙女）

> 目标：把“编程能力框架”推进为可执行的训练—评测—入账闭环。当前仍是微型合成题阶段，不代表真实仓库级编码能力。

## 已加入
- `amika_ng/selfmodel/coding_eval.py`
  - 固定 10 道自写 Python 小题（算术/条件/字符串/列表/递归/数学），题目 prompt 与训练 prompt 分离。
  - `extract_code` 提取 fenced block 或正文代码。
  - 独立 `python -I` 子进程 + 超时运行单测，输出 `pass@1`、`syntax_rate`、`execution_rate`、分类通过率。
  - `record_coding_growth` 把 `pass_rate` 写入成长账本 `coding` 能力分。
  - 能力注册：`eval.coding_micro`。
- `tools/p1/build_coding_corpus.py`
  - clean-room 自写 20 个函数题 × 多种提示写法 + 4 条修 bug 题，共 164 对；训练/验证切分且不泄漏固定评测 prompt。
  - 输出混合训练集：编程样本重复 3 倍 + 通用种子语料回放 1 倍（444 + 571 = 1015 对），用于在学代码时保留通用对话。
- `experiments/eval_coding_p1.py`
  - 加载 P1 checkpoint，贪心生成代码，跑固定单测；同时评测未训练随机基线。
- `tools/p1/train.py` 修复：tokenizer 解码器从错误的 `tok.decoders = ...` 改为 `tok.decoder = decoders.ByteLevel()`，否则保存的分词器无法正确还原空格与中文。

## 本机真实运行（2026-12-23，CPU）
- 配置：`vocab=768, d_model=128, n_layers=2, n_heads=4, d_ff=384, max_seq=256`（约 0.5M 参数）。
- 数据：`coding_train_mixed.jsonl` 1015 对（444 编程 + 571 通用回放），验证 `coding_val.jsonl` 16 对。
- 训练：从零训练 600 步 + 续训到 1800 步；best step=1500，`val_loss=0.2420`、`gate_loss=0.2420`。
- 固定微评测：随机基线 `0/10 (0%)`，训练后 `1/10 (10%)`（`add` 通过），`syntax_rate=0.5`、`execution_rate=0.5`。
- 结果文件：`experiments/coding_eval_tiny_results.json`；外部运行目录 `C:\Users\Terry\DoubaoWork\kaggle_publish\coding_tiny`；成长账本写入 `coding=0.1`。
- 注意：十题小样本、新提示措辞泛化仍弱；0.5M 参数模型能学会部分语法，不足以宣称真实编码能力或正迁移。

## 复现
```powershell
$repo='C:\Users\Terry\DoubaoWork\chats\2026-12-20\new-chat\AmikaNG'
$out='C:\Users\Terry\DoubaoWork\kaggle_publish\coding_tiny'
$py='C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe'
$env:PYTHONPATH="$repo;C:\Users\Terry\DoubaoWork\AmikaTest\runtime\pydeps;$repo\tools\p1"
& $py tools\p1\build_coding_corpus.py --out-dir "$out\corpus" --coding-repeat 3 --replay-repeat 1
& $py tools\p1\train.py --corpus "$out\corpus\coding_train_mixed.jsonl" --val "$out\corpus\coding_val.jsonl" --config "$out\tiny_config.json" --steps 1800 --batch 8 --lr 8e-4 --warmup 60 --save-every 300 --ckpt-dir "$out\ckpt2" --device cpu
& $py experiments\eval_coding_p1.py --ckpt "$out\ckpt2\best.pt" --tokenizer "$out\ckpt2\tokenizer.json" --config "$out\tiny_config.json" --out "$repo\experiments\coding_eval_tiny_results.json" --ledger-dir "$out\growth_ledger"
```

## 下一步缺口
- 把代码语料扩到真实公开许可题库/仓库级任务（只登记思想/链接，不复制未授权源码），并做防泄漏切分。
- 用 58.5M P1 v3 在 GPU 上做代码课程学习 + 通用回放，与 v3 同预算对照。
- 增加函数签名/边界条件/修 bug 三类评测，不只测 10 道小题。
- 把 `coding_eval` 接入统一 `eval_harness` 的报告与成长账本学期门禁。
