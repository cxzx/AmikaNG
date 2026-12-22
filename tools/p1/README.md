# P1 云训练 kit（千万参数 · 预算约束版）

基础设施许可：PyTorch（BSD-3）、tokenizers（Apache-2.0）——仅训练/推理基础设施；
模型结构（`model.py`）、权重、语料管线自研 clean-room。目标与预算见
[../../docs/ROADMAP_PRODUCTION.md](../../docs/ROADMAP_PRODUCTION.md) §6。

## 文件

- `model.py`：自研 decoder-only Transformer（配置驱动：vocab/d_model/n_layers/n_heads/d_ff/max_seq）。
- `train.py`：AdamW + warmup/cosine + 梯度累积 + fp16(仅CUDA) + 检查点断点续训 + **评测门防回退**（gate 不回退才存 best.pt）。
- `convert.py`：检查点 ↔ npz 互转（离线分发/本机同族加载）。
- `export_corpus.py`：本机自研语料+教师示范 → jsonl（零成本本地步骤）。
- `eval_gate.jsonl`：固定评测门集（身份/多语/数学/工具安全/隐私拒答），入库防回退。
- `seed_corpus.jsonl`：小种子语料（入库，Kaggle 首跑可复现）。
- `p1.json` / `smoke.json`：千万级正式配置 / 本机 CPU smoke 配置。
- `requirements.txt`：依赖钉版（**tokenizers 必须 <1.0**：1.0 移除了 trainers 训练 API）。

## Kaggle 首跑（免费 30h/周）

1. 新建 Notebook，GPU 选 T4×2 或 P100；上传 `model.py / train.py / eval_gate.jsonl / seed_corpus.jsonl`。
2. `!pip -q install -r requirements.txt`（tokenizers 钉 <1.0；1.0 已删 trainers，装错会训不了 BPE）。
3. 首跑（千万级配置见下）：
   `!python train.py --corpus seed_corpus.jsonl --config p1.json --steps 6000 --batch 8 --accum 8 --ckpt-dir ckpt --eval-gate eval_gate.jsonl`
   其中 `p1.json`：`{"vocab":32000,"d_model":512,"n_layers":8,"n_heads":8,"d_ff":2048,"max_seq":1024}`
   （种子语料小，首跑目的是验证闭环与门禁；正式跑换 `export_corpus.py` 导出的全量语料并扩语料到 10万+ 对。）
4. 中断/配额用完：下载 `ckpt/last.pt`；下次 `--resume last.pt` 续训（竞价实例同理）。
5. 验收：`best.pt` 的 gate_loss 不高于历史 best；把 `last.pt/best.pt` 下载回本机 `data/p1/`。

## 竞价实例（¥1~2/小时 24GB）

同命令；`--device cuda` 自动 fp16；被抢占后 `--resume` 续训。检查点每 500 步落盘，丢失上限 500 步。

## 回本机 / 服务化

- `python convert.py to_npz ckpt/best.pt data/p1/best.npz` 离线分发。
- serving 先端云混合（本机小模型兜底 + 云端 P1 补低置信），见路线图 P4；千万级 INT8 可上 CPU VM。

## 如实边界

- 种子语料仅千条级，首跑 val/gate 会过拟合小语料——**不代表生产质量**；质量靠语料规模与评测门迭代。
- 本机 CPU 只跑单测与导出；训练在免费/竞价 GPU 上完成。

## 本机已验证（2026-12-22，CPU）

- `tests/test_p1_kit.py` 5 项全绿：前向形状/过拟合下降/断点续训等价/npz 往返/门集格式。
- smoke 全链路：BPE 自训 → 24 步（accum=2）→ 门禁两次保存 best（gate 7.254→7.069）→ `convert.py` npz 往返元数据一致。
- 语料导出 571 对（train 514 / val 57），含种子+扩展+教师示范+增广变体。