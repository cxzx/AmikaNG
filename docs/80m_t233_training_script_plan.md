# T233 青龙 80M｜Kaggle/Colab T4 训练脚本与稳定性监控方案

- 编写：薪火（科研工程师）｜任务：T233
- 证据等级声明：本文件为**执行方案与脚本骨架**，不是实测报告。除「参数量按 78.5M 口径」外，所有吞吐量、显存峰值、训练时长、loss 数值均为**待验证**，须上 T4 实跑后回填日志。

## 1. 口径与硬约束

1. **真实参数量以 78.5M 为准**：文档、日志、汇报统一写「目标口径 78.5M（精确值以模型实例 `sum(p.numel() for p in model.parameters())` 实测打印为准）」，不用「80M」四舍五入值冒充实测参数量。
2. **精度策略**：Kaggle Tesla T4 是 Turing 架构，不支持 BF16 硬件加速，**T4 统一用 FP16 autocast + GradScaler**；BF16 仅在 Ampere+（如 A100/RTX30 系）且 `torch.cuda.is_bf16_supported()` 为真时使用。**LM head 计算保持 FP32**（输出 logits 在交叉熵前 `.float()`），降低 logits 溢出与 loss spike 风险。
3. **续训不丢状态**：checkpoint 同时保存 `model`、`optimizer`、`lr_scheduler`、`scaler`（若启用）、`step`、`rng`（python/numpy/torch/cuda）与 `args` 快照。
4. **不冒充已训练权重**：骨架只做续训/训练执行，启动时必须从指定 `--init_ckpt` 或 `--resume` 加载，禁止随机初始化后直接宣称「续训完成」。

## 2. 参数表（候选起点，T4 实测前全部标注待验证）

| 参数 | 候选值 | 状态与说明 |
|---|---|---|
| 真实参数量口径 | 78.5M | 任务指定口径；启动时打印精确 `numel` 核对（待验证） |
| d_model | 768 | 候选（待验证）；以实际模型 config 为准，不一致则拒绝启动 |
| 层数 n_layer | 12 | 候选（待验证） |
| head_dim / n_head | 64 / 12 | 12×64=768，与 d_model 对齐（待验证） |
| FFN 维度 | 2048（SwiGLU 实际 hidden） | 与候选权重和 `80m_gate.py` 一致；旧版写的 3072 已修正 |
| seq_len | 1024 | 候选（待验证），OOM 先降 512 |
| micro_batch | 8 | 单卡候选（待验证）；OOM 按 8→4→2 降档 |
| grad_accum | 16 | 等效 batch=128 序列（待验证），降 micro_batch 时同比放大保持等效 batch |
| lr | 3e-4（续训可降至 1.5e-4） | 待验证，续训优先用较低 lr 稳曲线 |
| warmup / 调度 | WSD：A 阶段 warmup 90 + stable 300 + decay 210；B 阶段 warmup 60 + stable 240 + decay 300 | 与 `data/supermodel_80m/curriculum_80m.json` v2 一致；每阶段 600 步，共 1200 步 |
| grad_clip | 1.0 | 全局梯度范数裁剪阈值；告警阈值另设 5.0 |
| LM head 精度 | FP32（`logits.float()`） | 硬约束，不随 autocast 降为 BF16 |
| 混合精度 | T4：FP16 autocast + GradScaler；Ampere+：BF16 | T4 不支持 BF16 硬件加速 |
| checkpoint 间隔 | 每 500 step 且至少保留最近 3 个 | 待验证，另存 `last.pt` 供快速续训 |
| 监控间隔 | 每 10 step 记 loss/lr/grad_norm；每 50 step 记显存 | 显存用 `torch.cuda.max_memory_allocated()` |

## 3. Kaggle / Colab T4 训练流程

1. **环境准备**：确认 GPU 为 Tesla T4（`nvidia-smi`，16GB 显存），安装匹配 CUDA 的 PyTorch；打印 `torch.__version__`、CUDA 版本、GPU 名。Kaggle 工作集/数据集挂载只读输入（init checkpoint、tokenized 数据），输出写 `/kaggle/working/`（Colab 写 `/content/drive/MyDrive/...` 或本地后打包下载）。
2. **数据校验**：续训前核对数据 token 化口径、vocab、seq_len 与上次训练一致；数据/超参任何 diff 写入 `run_config.json`，用于后续偏差归因（数据/实现/超参/环境/评测五类）。
3. **启动续训**：加载 init checkpoint 权重与 optimizer 状态；若续训变更了 world_size 或梯度累积，只继承权重与 step，并记录「部分续训」标记。
4. **冒烟测试（必做）**：先 `--steps 20` 跑 20 步，确认 loss 有限、无 OOM、checkpoint 可写可读；冒烟不过禁止进入长训。
5. **正式训练与守护**：外层 shell 循环包裹训练命令，非零退出时若存在 `last.pt` 则自动以 `--resume last.pt` 重启，最多自动重启 3 次；超过次数停止并保留现场日志。
6. **收尾与拉回**：训练结束保存 `final.pt`、训练曲线 CSV/JSONL 与完整 stdout 日志；Kaggle 用 Output 下载，Colab 复制到 Drive 后拉回本地核验 SHA-256 与加载测试。

## 4. 断点续训规则

- 保存采用「写临时文件 `last.pt.tmp` → `os.replace` 原子替换」，避免断电/断连留下半截文件。
- 恢复顺序：先建模型与优化器 → 载 `model`/`optimizer` → 恢复 `scaler`（若有）→ 恢复 `scheduler` 与 `step` → 恢复 RNG → 数据 sampler 按 `step * micro_batch * grad_accum` 跳过已训 batch（或恢复 sampler state）。
- 续训后前 20 步单独观察 loss 是否跳变；若与断点前均值偏差 >50%（待验证阈值），告警并核查 RNG/数据偏移是否对齐。

## 5. Loss spike 回退与告警规则

记滚动窗口 W=50 步的 loss 中位数 `M`（窗口内剔除 NaN/Inf 前先触发熔断）：

| 级别 | 触发条件 | 自动动作 | 告警输出 |
|---|---|---|---|
| 熔断（致命） | loss 或 grad_norm 出现 NaN/Inf；非有限权重 | 立即停止当前步，不更新参数；回退 | 写 `ALERT.json`（step/loss/grad_norm/lr），退出码非 0 交外层重启 |
| 严重 spike | 当前 loss > 2.5×`M` 且连续 3 步成立 | 回退到最近 `good.pt`（最近一个满足 spike 判定的 checkpoint），lr 临时乘 0.5（下限为原 lr 的 1/8），跳过当前数据 batch 顺序按原索引继续 | 记录回退前后路径、step、loss 比值到 `spike_events.jsonl` |
| 轻度波动 | 当前 loss > 1.5×`M` 或 grad_norm > 5.0 | 不中断，本步梯度已 clip=1.0；连续出现则把 lr 乘 0.8 并记事件 | 控制台 WARN + 写 JSONL |
| 回退上限 | 同一 run 回退 ≥3 次 | 终止自动回退，保存现场退出 | 标记「需人工归因」，禁止无限回退刷步数 |

`good.pt` 只在「最近 50 步无 spike 且 loss 有限」时更新，避免把 spike 状态存成安全点。所有阈值（1.5×/2.5×/0.5 倍 lr）均为**初始候选，待 T4 实测校准**。

## 6. 核心训练循环骨架（≤80 行，可嵌入续训脚本）

```python
import os, json, math, random, time, torch

def save_ckpt(path, model, opt, sched, step, cfg):
    tmp = path + ".tmp"
    torch.save({"model": model.state_dict(), "opt": opt.state_dict(),
                "sched": sched.state_dict(), "step": step, "cfg": cfg,
                "rng": (random.getstate(), torch.get_rng_state(),
                        torch.cuda.get_rng_state())}, tmp)
    os.replace(tmp, path)

@torch.no_grad()
def good_to_save(hist, step):
    return len(hist) >= 50 and all(math.isfinite(x) for x in hist[-50:])

def train(model, batches, opt, sched, cfg, start_step=0, out_dir="ckpt"):
    os.makedirs(out_dir, exist_ok=True)
    # T4：use_bf16 为 False，必须改用 torch.cuda.amp.GradScaler + autocast(dtype=torch.float16)
    use_bf16 = torch.cuda.is_available() and torch.cuda.is_bf16_supported()
    opt.zero_grad(set_to_none=True)
    hist, step, micro, rollbacks = [], start_step, 0, 0
    lr0, clip = cfg["lr"], cfg.get("grad_clip", 1.0)
    log = open(os.path.join(out_dir, "train.jsonl"), "a", encoding="utf-8")
    for x, y in batches:  # 续训时由外部按 start_step 跳过已训 batch
        if step >= cfg["max_steps"]:
            break
        x, y = x.cuda(non_blocking=True), y.cuda(non_blocking=True)
        with torch.autocast("cuda", dtype=torch.bfloat16, enabled=use_bf16):
            logits = model(x)
        loss = torch.nn.functional.cross_entropy(
            logits.float().view(-1, logits.size(-1)), y.view(-1))  # FP32 LM head
        (loss / cfg["grad_accum"]).backward()
        micro += 1
        hist.append(loss.item())
        finite = math.isfinite(loss.item())
        if not finite:
            save_ckpt(os.path.join(out_dir, "crash.pt"), model, opt, sched, step, cfg)
            raise RuntimeError(f"non-finite loss at step {step}: {loss.item()}")
        if micro % cfg["grad_accum"] == 0:
            gn = torch.nn.utils.clip_grad_norm_(model.parameters(), clip)
            opt.step(); sched.step(); opt.zero_grad(set_to_none=True)
            step += 1
            window = hist[-50:-1] or [loss.item()]
            med = sorted(window)[len(window) // 2]
            rec = {"step": step, "loss": loss.item(), "med50": med, "lr": sched.get_last_lr()[0],
                   "gn": float(gn), "mem_mb": torch.cuda.max_memory_allocated() / 2**20 if torch.cuda.is_available() else 0}
            log.write(json.dumps(rec) + "\n"); log.flush()
            if loss.item() > 2.5 * med or float(gn) > 5.0:  # spike 候选阈值（待验证）
                if loss.item() > 2.5 * med and sum(v > 2.5 * med for v in hist[-3:]) == 3:
                    rollbacks += 1
                    if rollbacks > 3:
                        raise RuntimeError("rollback limit exceeded; manual attribution required")
                    ck = torch.load(os.path.join(out_dir, "good.pt"), weights_only=False)
                    model.load_state_dict(ck["model"]); opt.load_state_dict(ck["opt"])
                    for g in opt.param_groups:
                        g["lr"] = max(g["lr"] * 0.5, lr0 / 8)
            if good_to_save(hist, step):
                save_ckpt(os.path.join(out_dir, "good.pt"), model, opt, sched, step, cfg)
            if step % cfg.get("save_every", 500) == 0:
                save_ckpt(os.path.join(out_dir, "last.pt"), model, opt, sched, step, cfg)
    save_ckpt(os.path.join(out_dir, "last.pt"), model, opt, sched, step, cfg)
