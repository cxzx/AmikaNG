"""青云 80M × 多模态适配器（2026-12-30）

在 80M 文本 backbone 上增加轻量多模态输入适配器，使同一个 80M 模型本体可接收
图像/音频/视频/事件/深度/热成像/IMU/触觉/环境/生理 共 10 类媒体输入（+文本 = 11 模态）。
训练脚本本身不虚构能力：多模态门禁按真实 greedy 生成与 teacher-forcing 准确率判定。
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn as nn
import torch.nn.functional as F

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _load_mm_v4():
    path = ROOT / "experiments" / "train_multimodal_qinglong.py"
    spec = importlib.util.spec_from_file_location("amika_mm_v4_train", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _load_selflm_module(path: Path):
    spec = importlib.util.spec_from_file_location("amika_torch_selflm", path)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def _forward_embeds(self, x):
    cos, sin = self._rope_tables(x.shape[1], x.device)
    for b in self.blocks:
        x = b(x, cos, sin)
    return self.lnf(x) @ self.wte.weight.t()


class Multimodal80MAdapter(nn.Module):
    """把 10 类媒体压成前缀 token；80M 文本 Transformer 仍是唯一骨干。"""

    N_TEXT = 0
    MOD_IMAGE = 1
    MOD_AUDIO = 2
    MOD_VIDEO = 3
    MOD_EVENT = 4
    MOD_DEPTH = 5
    MOD_THERMAL = 6
    MOD_SENSOR0 = 7
    MOD_SENSOR1 = 8
    MOD_SENSOR2 = 9
    MOD_SENSOR3 = 10
    N_MOD = 11

    def __init__(self, d_model: int = 768, max_media_tokens: int = 96, event_vocab: int = 32):
        super().__init__()
        self.d_model = int(d_model)
        self.max_media_tokens = int(max_media_tokens)
        self.event_vocab = int(event_vocab)
        self.mod_emb = nn.Embedding(self.N_MOD, self.d_model)
        self.pos_emb = nn.Embedding(self.max_media_tokens, self.d_model)
        self.patch = nn.Conv2d(3, self.d_model, kernel_size=4, stride=4, bias=False)
        self.audio_conv = nn.Conv1d(32, self.d_model, kernel_size=16, stride=16)
        self.sensor_proj = nn.Linear(4 * 8, self.d_model)
        self.event_emb = nn.Embedding(self.event_vocab, self.d_model)
        self.media_norm = nn.LayerNorm(self.d_model)
        self.apply(self._init_weights)

    @staticmethod
    def _init_weights(m):
        if isinstance(m, nn.Embedding):
            nn.init.normal_(m.weight, mean=0.0, std=0.02)
        elif isinstance(m, (nn.Conv1d, nn.Conv2d, nn.Linear)):
            nn.init.normal_(m.weight, mean=0.0, std=0.02)
            if getattr(m, "bias", None) is not None:
                nn.init.zeros_(m.bias)
        elif isinstance(m, nn.LayerNorm):
            nn.init.ones_(m.weight)
            nn.init.zeros_(m.bias)

    def _tokens(self, x: torch.Tensor, mod_id: int, pos_offset: int = 0) -> torch.Tensor:
        # x: (T, d)
        T = x.shape[0]
        if T > self.max_media_tokens - pos_offset:
            raise ValueError(f"media tokens {T} exceed capacity")
        pos = torch.arange(T, device=x.device) + pos_offset
        mod = torch.full((T,), int(mod_id), dtype=torch.long, device=x.device)
        return self.media_norm(x) + self.mod_emb(mod) + self.pos_emb(pos)

    def encode_media_dict(self, media: dict) -> torch.Tensor:
        chunks = []
        device = self.mod_emb.weight.device
        if "image" in media:
            arr = torch.as_tensor(np.asarray(media["image"], dtype=np.float32), device=device)
            x = arr.permute(2, 0, 1).unsqueeze(0)
            x = F.adaptive_avg_pool2d(x, (16, 16))
            y = self.patch(x).flatten(2).transpose(1, 2)[0]  # (16,d)
            chunks.append(self._tokens(y, self.MOD_IMAGE))
        if "depth" in media:
            arr = torch.as_tensor(np.asarray(media["depth"], dtype=np.float32), device=device)
            x = F.adaptive_avg_pool2d(arr.permute(2, 0, 1).unsqueeze(0), (16, 16))
            y = self.patch(x).flatten(2).transpose(1, 2)[0]
            chunks.append(self._tokens(y, self.MOD_DEPTH))
        if "thermal" in media:
            arr = torch.as_tensor(np.asarray(media["thermal"], dtype=np.float32), device=device)
            x = F.adaptive_avg_pool2d(arr.permute(2, 0, 1).unsqueeze(0), (16, 16))
            y = self.patch(x).flatten(2).transpose(1, 2)[0]
            chunks.append(self._tokens(y, self.MOD_THERMAL))
        if "video" in media:
            arr = torch.as_tensor(np.asarray(media["video"], dtype=np.float32), device=device)
            frames = []
            for i in range(arr.shape[0]):
                x = F.adaptive_avg_pool2d(arr[i].permute(2, 0, 1).unsqueeze(0), (16, 16))
                frames.append(self.patch(x).flatten(2).transpose(1, 2)[0])
            chunks.append(self._tokens(torch.cat(frames, dim=0), self.MOD_VIDEO))
        if "audio" in media:
            arr = torch.as_tensor(np.asarray(media["audio"], dtype=np.float32), device=device)
            # (128,32) mel -> (1,32,128)
            x = arr.transpose(0, 1).unsqueeze(0)
            y = self.audio_conv(x).transpose(1, 2)[0]  # (8,d)
            chunks.append(self._tokens(y, self.MOD_AUDIO))
        if "event_ids" in media:
            ids = torch.as_tensor(np.asarray(media["event_ids"], dtype=np.int64), device=device)
            ids = torch.clamp(ids, 0, self.event_vocab - 1)
            y = self.event_emb(ids)
            chunks.append(self._tokens(y, self.MOD_EVENT))
        if "sensor" in media:
            arr = torch.as_tensor(np.asarray(media["sensor"], dtype=np.float32), device=device)
            # (32,8) -> (8,32); 每 4 帧拼成 32 维
            y = self.sensor_proj(arr.reshape(8, 32))
            kind = int(np.asarray(media.get("sensor_type", 0)).reshape(-1)[0])
            kind = max(0, min(3, kind))
            chunks.append(self._tokens(y, self.MOD_SENSOR0 + kind))
        if not chunks:
            raise ValueError("empty media dict")
        out = torch.cat(chunks, dim=0)
        if out.shape[0] > self.max_media_tokens:
            out = out[: self.max_media_tokens]
        return out

    def export_npz(self, path: str | Path, extra_meta: dict | None = None):
        p = {}
        for k, v in self.state_dict().items():
            p[k] = v.detach().cpu().numpy().astype(np.float32)
        meta = {
            "kind": "amika80m_multimodal_adapter",
            "d_model": self.d_model,
            "max_media_tokens": self.max_media_tokens,
            "event_vocab": self.event_vocab,
            "modalities": [
                "text", "image", "audio", "video", "event", "depth", "thermal",
                "imu", "tactile", "env", "physio",
            ],
        }
        if extra_meta:
            meta.update(extra_meta)
        p["__meta__"] = np.array(json.dumps(meta, ensure_ascii=False))
        np.savez_compressed(str(path), **p)

    @classmethod
    def from_npz(cls, path: str | Path):
        z = np.load(str(path), allow_pickle=False)
        meta = json.loads(str(z["__meta__"].item())) if "__meta__" in z.files else {}
        obj = cls(
            d_model=int(meta.get("d_model", 768)),
            max_media_tokens=int(meta.get("max_media_tokens", 96)),
            event_vocab=int(meta.get("event_vocab", 32)),
        )
        state = {k: torch.from_numpy(z[k]) for k in z.files if k != "__meta__"}
        obj.load_state_dict(state, strict=True)
        return obj, meta


class TorchMMModel(nn.Module):
    def __init__(self, backbone: nn.Module, adapter: Multimodal80MAdapter):
        super().__init__()
        self.backbone = backbone
        self.adapter = adapter
        if not hasattr(self.backbone, "forward_embeds"):
            import types
            self.backbone.forward_embeds = types.MethodType(_forward_embeds, self.backbone)

    def embed_text(self, ids: torch.Tensor) -> torch.Tensor:
        x = self.backbone.wte(ids)
        mod = torch.zeros_like(ids)
        x = x + self.adapter.mod_emb(mod)
        return x

    def encode_batch(self, prompt_ids: torch.Tensor, answer_ids: torch.Tensor,
                     media_list: list[dict]):
        # 同一任务内媒体 token 数一致
        media_tokens = [self.adapter.encode_media_dict(m) for m in media_list]
        L = media_tokens[0].shape[0]
        if any(m.shape[0] != L for m in media_tokens):
            # 容错：截到最小长度
            L = min(m.shape[0] for m in media_tokens)
            media_tokens = [m[:L] for m in media_tokens]
        media = torch.stack(media_tokens, dim=0)  # (B,L,d)
        prompt = self.embed_text(prompt_ids)  # (B,P,d)
        answer = self.embed_text(answer_ids)  # (B,A,d)
        return media, prompt, answer

    def forward_loss(self, prompt_ids, answer_ids, media_list, answer_lens):
        media, prompt, answer = self.encode_batch(prompt_ids, answer_ids, media_list)
        x = torch.cat([media, prompt, answer], dim=1)
        logits = self.backbone.forward_embeds(x)
        B, L, _ = media.shape
        P = prompt.shape[1]
        A = answer.shape[1]
        labels = torch.full((B, L + P + A), -100, dtype=torch.long, device=x.device)
        for i, n in enumerate(answer_lens):
            labels[i, L + P:L + P + int(n)] = answer_ids[i, :int(n)]
        shift_logits = logits[:, :-1, :].contiguous()
        shift_labels = labels[:, 1:].contiguous()
        loss = F.cross_entropy(
            shift_logits.view(-1, shift_logits.shape[-1]),
            shift_labels.view(-1),
            ignore_index=-100,
        )
        return loss, logits

    @torch.no_grad()
    def greedy_generate(self, prompt_ids: list[int], media: dict, tokenizer,
                        end_id: int, max_new: int = 12) -> str:
        self.eval()
        device = next(self.parameters()).device
        media_t = self.adapter.encode_media_dict(media).unsqueeze(0)
        p_ids = torch.tensor([prompt_ids], dtype=torch.long, device=device)
        seq = torch.cat([media_t, self.embed_text(p_ids)], dim=1)
        out_ids: list[int] = []
        for _ in range(max_new):
            logits = self.backbone.forward_embeds(seq)
            nxt = int(torch.argmax(logits[0, -1]).item())
            if nxt == int(end_id):
                break
            out_ids.append(nxt)
            nid = torch.tensor([[nxt]], dtype=torch.long, device=device)
            seq = torch.cat([seq, self.embed_text(nid)], dim=1)
            if seq.shape[1] >= self.backbone.cfg.get("max_seq", 1024) - 1:
                break
        try:
            return tokenizer.decode(out_ids)
        except Exception:
            return ""


# ---------------- 多模态数据集（10 类媒体，13 个任务） ----------------

def build_mm_dataset(per_class: int, seed: int, split: str = "train"):
    mm = _load_mm_v4()
    rng = np.random.default_rng(int(seed))
    is_train = split == "train"
    out: list[dict] = []

    def add(task: str, prompt: str, ans: str, media: dict):
        out.append({"task": task, "prompt": prompt, "answer": ans, "media": media})

    # 1 图像颜色
    for ans, color in mm.IMAGE_CLASSES:
        for _ in range(per_class):
            add("image_color", mm.PROMPT_IMAGE_COLOR, ans, {"image": mm._image_sample(rng, color)})
    # 2 屏幕状态
    for ans in mm.SCREEN_CLASSES:
        for _ in range(per_class):
            add("image_screen", mm.PROMPT_IMAGE_SCREEN, ans, {"image": mm._screen_sample(rng, ans)})
    # 3 音频音高
    for ans, freq in mm.AUDIO_CLASSES:
        for _ in range(per_class):
            add("audio_pitch", mm.PROMPT_AUDIO_PITCH, ans, {"audio": mm._pitch_sample_v2(rng, freq)})
    # 4 视频动作
    vblocks = [3, 4, 5] if is_train else [4]
    for ans, direction in mm.VIDEO_CLASSES:
        for _ in range(per_class):
            block = int(rng.choice(vblocks))
            add("video_motion", mm.PROMPT_VIDEO_MOTION, ans,
                {"video": mm._video_sample(rng, direction, block=block)})
    # 5 事件
    ev_per = max(4, per_class // 3)
    for idx, item in enumerate(mm.EVENT_CLASSES):
        for _ in range(ev_per):
            add("event", mm.PROMPT_EVENT, item[1],
                {"event_ids": np.asarray([idx], dtype=np.int64)})
    # 6 音画联合
    omni_pairs = mm._omni_av_pairs()
    n_omni = max(4, per_class // max(1, len(omni_pairs) // 3))
    for ans, direction, freq in omni_pairs:
        for _ in range(n_omni):
            block = int(rng.choice(vblocks))
            add("omni_av", mm.PROMPT_OMNI_AV, ans, {
                "video": mm._video_sample(rng, direction, block=block),
                "audio": mm._pitch_sample_v2(rng, freq),
            })
    # 7 界面事件联合
    scr_ev = mm._omni_screen_pairs()
    n_se = max(2, per_class // 6)
    for ans, screen, ev_idx in scr_ev:
        for _ in range(n_se):
            add("omni_screen_event", mm.PROMPT_OMNI_SCREEN_EVENT, ans, {
                "image": mm._screen_sample(rng, screen),
                "event_ids": np.asarray([ev_idx], dtype=np.int64),
            })
    # 8 深度 9 热成像
    for ans, loc in mm.DEPTH_CLASSES:
        for _ in range(per_class):
            add("depth_state", mm.PROMPT_DEPTH, ans, {"depth": mm._depth_sample(rng, loc)})
    for ans, loc in mm.THERMAL_CLASSES:
        for _ in range(per_class):
            add("thermal_state", mm.PROMPT_THERMAL, ans, {"thermal": mm._thermal_sample(rng, loc)})
    # 10-13 四类传感器（共享 sensor 输入，sensor_type 区分 IMU/触觉/环境/生理）
    sensor_spec = [
        ("imu_state", mm.PROMPT_IMU, mm.IMU_CLASSES, 0, mm._imu_sample),
        ("tactile_state", mm.PROMPT_TACTILE, mm.TACTILE_CLASSES, 1, mm._tactile_sample),
        ("env_state", mm.PROMPT_ENV, mm.ENV_CLASSES, 2, mm._env_sample),
        ("physio_state", mm.PROMPT_PHYSIO, mm.PHYSIO_CLASSES, 3, mm._physio_sample),
    ]
    for task, prompt, classes, kind, fn in sensor_spec:
        for ans, label in classes:
            for _ in range(per_class):
                add(task, prompt, ans, {
                    "sensor": fn(rng, label),
                    "sensor_type": np.asarray(kind, dtype=np.int64),
                })
    return out


class EncodedTaskData:
    def __init__(self, samples: list[dict], tokenizer, end_id: int):
        self.samples = samples
        self.tokenizer = tokenizer
        self.end_id = int(end_id)
        self.by_task: dict[str, list[dict]] = {}
        for s in samples:
            p = list(tokenizer.encode(s["prompt"]))
            a = list(tokenizer.encode(s["answer"])) + [self.end_id]
            self.by_task.setdefault(s["task"], []).append({**s, "prompt_ids": p, "answer_ids": a})


def collate_task(items: list[dict], pad_id: int = 0):
    prompt_ids = torch.tensor([x["prompt_ids"] for x in items], dtype=torch.long)
    max_a = max(len(x["answer_ids"]) for x in items)
    ans = torch.full((len(items), max_a), pad_id, dtype=torch.long)
    lens = []
    for i, x in enumerate(items):
        ans[i, : len(x["answer_ids"])] = torch.tensor(x["answer_ids"], dtype=torch.long)
        lens.append(len(x["answer_ids"]))
    return prompt_ids, ans, [x["media"] for x in items], lens


@torch.no_grad()
def evaluate_mm(model: TorchMMModel, val: EncodedTaskData, *, gen_per_task: int = 0,
                max_new: int = 12):
    model.eval()
    device = next(model.parameters()).device
    tf_report = {}
    gen_report = {}
    for task, items in val.by_task.items():
        # teacher-forcing exact-match，每次 16 条
        correct = 0
        total = 0
        for i in range(0, len(items), 16):
            batch = items[i:i + 16]
            p, a, media, _lens = collate_task(batch)
            p = p.to(device); a = a.to(device)
            media_t, prompt, answer = model.encode_batch(p, a, media)
            x = torch.cat([media_t, prompt, answer], dim=1)
            logits = model.backbone.forward_embeds(x)
            L = media_t.shape[1]; P = prompt.shape[1]
            # 在答案位置逐个取 argmax（teacher forcing），与答案序列比对
            start = L + P - 1
            for j, item in enumerate(batch):
                # logits positions start .. start+len-1 predict answer tokens
                preds = logits[j, start:start + len(item["answer_ids"])].argmax(dim=-1).tolist()
                if preds == item["answer_ids"]:
                    correct += 1
                total += 1
        tf_report[task] = {"correct": correct, "total": total,
                           "acc": (correct / total) if total else 0.0}
        if gen_per_task and len(items):
            picks = items[: min(gen_per_task, len(items))]
            gc = 0
            for item in picks:
                out = model.greedy_generate(item["prompt_ids"], item["media"],
                                            val.tokenizer, val.end_id, max_new=max_new)
                if out.strip() == str(item["answer"]).strip():
                    gc += 1
            gen_report[task] = {"correct": gc, "total": len(picks),
                                "acc": gc / len(picks) if picks else 0.0}
    return tf_report, gen_report


def text_probe_loss(model: TorchMMModel, data_npz: str | Path | None, device) -> dict:
    """在 MM 训练前后检查文本能力没有被破坏（若提供 10M/80M 文本 val 数据则计算 NLL 差）。"""
    if not data_npz:
        return {"text_checked": False}
    z = np.load(str(data_npz), allow_pickle=False)
    if "val_x" not in z.files or "val_y" not in z.files:
        return {"text_checked": False, "reason": "val_x/val_y absent"}
    x = torch.from_numpy(z["val_x"][:32]).long().to(device)
    y = torch.from_numpy(z["val_y"][:32]).long().to(device)
    model.eval()
    with torch.no_grad():
        logits = model.backbone(x)
        loss = F.cross_entropy(logits.reshape(-1, logits.shape[-1]), y.reshape(-1),
                               ignore_index=-100).item()
        acc = (logits.argmax(-1) == y).float().mean().item()
    return {"text_checked": True, "val_loss": float(loss), "token_acc": float(acc)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--selflm", required=True, help="torch_selflm.py 路径")
    ap.add_argument("--backbone", required=True, help="80M text model.npz 路径")
    ap.add_argument("--tokenizer", required=True, help="tokenizer.json 路径")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--steps", type=int, default=800)
    ap.add_argument("--batch", type=int, default=24)
    ap.add_argument("--lr", type=float, default=1e-3)
    ap.add_argument("--per-class-train", type=int, default=80)
    ap.add_argument("--per-class-val", type=int, default=16)
    ap.add_argument("--seed", type=int, default=20261230)
    ap.add_argument("--eval-every", type=int, default=200)
    ap.add_argument("--gen-per-task", type=int, default=8, help="最终门禁每条任务 greedy 生成条数")
    ap.add_argument("--unfreeze-last", type=int, default=0,
                    help="解冻最后 N 层文本 block 与 lnf；0=仅训练适配器")
    ap.add_argument("--eval-only", action="store_true")
    ap.add_argument("--adapter", default="", help="eval-only 时加载已有 adapter.npz")
    ap.add_argument("--data-npz", default="", help="可选文本 val 数据，用于检查文本 NLL 未破坏")
    args = ap.parse_args()

    torch.manual_seed(args.seed)
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    out_dir = Path(args.out_dir); out_dir.mkdir(parents=True, exist_ok=True)
    print(f"device={device} cuda={torch.cuda.is_available()} steps={args.steps}", flush=True)

    selflm_mod = _load_selflm_module(Path(args.selflm))
    backbone = selflm_mod.TorchLM.from_npz(args.backbone)
    backbone.to(device)
    d_model = int(backbone.cfg["d_model"])

    from amika_ng.selfmodel.tokenizer import SelfTokenizer
    tokenizer = SelfTokenizer.load(args.tokenizer)
    specials = getattr(tokenizer, "special_ids", {}) or {}
    end_id = int(specials.get("end", specials.get("<|end|>", 0)))

    adapter = Multimodal80MAdapter(d_model=d_model)
    model = TorchMMModel(backbone, adapter).to(device)
    n_adapter = sum(p.numel() for p in adapter.parameters())
    n_back = sum(p.numel() for p in backbone.parameters())
    print(f"backbone_params={n_back} adapter_params={n_adapter} total={n_back+n_adapter}", flush=True)

    # 冻结策略
    for p in backbone.parameters():
        p.requires_grad = False
    if args.unfreeze_last > 0:
        n = int(args.unfreeze_last)
        for b in list(backbone.blocks)[-n:]:
            for p in b.parameters():
                p.requires_grad = True
        for p in backbone.lnf.parameters():
            p.requires_grad = True

    if args.eval_only:
        if not args.adapter:
            raise SystemExit("--eval-only requires --adapter")
        ad_state, ad_meta = Multimodal80MAdapter.from_npz(args.adapter)
        adapter.load_state_dict(ad_state.state_dict())
        model.to(device)
        train_data = EncodedTaskData(build_mm_dataset(args.per_class_train, args.seed + 11, "val"), tokenizer, end_id)
        tf_rep, gen_rep = evaluate_mm(model, train_data, gen_per_task=args.gen_per_task)
        print("EVAL_TF", json.dumps(tf_rep, ensure_ascii=False), flush=True)
        print("EVAL_GEN", json.dumps(gen_rep, ensure_ascii=False), flush=True)
        return

    print("building datasets...", flush=True)
    t0 = time.time()
    train_raw = build_mm_dataset(args.per_class_train, args.seed + 1, "train")
    val_raw = build_mm_dataset(args.per_class_val, args.seed + 2, "val")
    train_data = EncodedTaskData(train_raw, tokenizer, end_id)
    val_data = EncodedTaskData(val_raw, tokenizer, end_id)
    print(f"dataset train={len(train_raw)} val={len(val_raw)} tasks={sorted(train_data.by_task)} build_s={time.time()-t0:.1f}", flush=True)

    params = [p for p in model.parameters() if p.requires_grad]
    opt = torch.optim.AdamW(params, lr=args.lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.CosineAnnealingLR(opt, T_max=max(1, args.steps), eta_min=args.lr * 0.05)

    tasks = sorted(train_data.by_task.keys())
    # 任务权重：组合任务/少样本类也保证被采样
    rng = np.random.default_rng(args.seed + 99)
    history = []
    pre_text = text_probe_loss(model, args.data_npz, device)
    print("PRETEXT", json.dumps(pre_text, ensure_ascii=False), flush=True)

    t_start = time.time()
    model.train()
    for step in range(1, args.steps + 1):
        task = tasks[int(rng.integers(len(tasks)))]
        pool = train_data.by_task[task]
        idx = rng.integers(len(pool), size=args.batch)
        batch = [pool[int(i)] for i in idx]
        p_ids, a_ids, media, answer_lens = collate_task(batch)
        p_ids = p_ids.to(device); a_ids = a_ids.to(device)
        loss, _ = model.forward_loss(p_ids, a_ids, media, answer_lens)
        opt.zero_grad(set_to_none=True)
        loss.backward()
        torch.nn.utils.clip_grad_norm_(params, 1.0)
        opt.step(); sched.step()
        if step % 50 == 0 or step == 1:
            lr_now = opt.param_groups[0]["lr"]
            print(f"[mm] step {step}/{args.steps} task={task} loss={loss.item():.4f} lr={lr_now:.2e} elapsed={time.time()-t_start:.1f}s", flush=True)
            history.append({"step": step, "task": task, "loss": float(loss.item()), "elapsed_s": round(time.time() - t_start, 1)})
        if args.eval_every and step % args.eval_every == 0:
            tf_rep, _ = evaluate_mm(model, val_data, gen_per_task=0)
            avg = float(np.mean([v["acc"] for v in tf_rep.values()]))
            print(f"[mm-eval] step {step} tf_avg={avg:.4f}", flush=True)
            model.train()

    tf_rep, gen_rep = evaluate_mm(model, val_data, gen_per_task=args.gen_per_task)
    post_text = text_probe_loss(model, args.data_npz, device)
    tf_avg = float(np.mean([v["acc"] for v in tf_rep.values()]))
    gen_avg = float(np.mean([v["acc"] for v in gen_rep.values()])) if gen_rep else 0.0
    tf_min = float(min(v["acc"] for v in tf_rep.values()))
    gen_min = float(min(v["acc"] for v in gen_rep.values())) if gen_rep else 0.0
    # 诚实门禁：所有 13 任务 teacher-forcing >=0.90 且 greedy >=0.80（若运行 greedy）
    passed = tf_min >= 0.90 and (not gen_rep or gen_min >= 0.80)
    metrics = {
        "kind": "amika80m_multimodal_gate",
        "passed": bool(passed),
        "backbone_params": int(n_back),
        "adapter_params": int(n_adapter),
        "total_params": int(n_back + n_adapter),
        "steps": int(args.steps),
        "batch": int(args.batch),
        "seed": int(args.seed),
        "unfreeze_last": int(args.unfreeze_last),
        "modalities": ["text", "image", "audio", "video", "event", "depth", "thermal", "imu", "tactile", "env", "physio"],
        "tasks": sorted(val_data.by_task),
        "tf_avg": tf_avg, "tf_min": tf_min,
        "gen_avg": gen_avg, "gen_min": gen_min,
        "teacher_forcing": tf_rep,
        "greedy_generation": gen_rep,
        "text_before": pre_text,
        "text_after": post_text,
        "elapsed_s": round(time.time() - t_start, 1),
        "history": history,
        "boundary": "全部为受控合成多模态数据；真实相机/麦克风/传感器尚未采集；多模态能力通过 80M backbone + 适配器实现，不冒充 V4 独立模型。",
    }
    adapter.export_npz(out_dir / "adapter.npz", extra_meta={
        "backbone_path": str(args.backbone),
        "backbone_params": int(n_back),
        "adapter_params": int(n_adapter),
        "gate_passed": bool(passed),
        "steps": int(args.steps),
    })
    (out_dir / "mm_gate.json").write_text(json.dumps(metrics, ensure_ascii=False, indent=2), encoding="utf-8")
    print("MM_GATE", json.dumps({"passed": passed, "tf_avg": tf_avg, "tf_min": tf_min,
                                 "gen_avg": gen_avg, "gen_min": gen_min}, ensure_ascii=False), flush=True)
    print("SAVED", str(out_dir / "adapter.npz"), flush=True)


if __name__ == "__main__":
    main()
