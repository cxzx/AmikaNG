"""青龙多模态检查点训练入口（clean-room，自研 NumPy 实现）。

训练一个统一 token 序列的 ``MultimodalTransformerLM``：
  * 图像分支：16x16 RGB 像素 -> VisionEncoder -> 图像 token；
  * 音频分支：64 帧 x 8 mel log-mel -> AudioEncoder -> 音频 token；
  * 文本分支：字符级提示 + 中文答案 -> 文本 token；
  * 三模态共用同一 Transformer 解码器，训练时仅文本位置计算交叉熵。

数据为受控可复核的多模态校验语料（颜色图 + 单音音高），用于验证
“像素/音频直接进入模型权重并生成文本”的完整闭环；不冒充大规模真实预训练。
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from amika_ng.selfmodel import media  # noqa: E402
from amika_ng.selfmodel.multimodal_core import (  # noqa: E402
    MultimodalTransformerLM, load_multimodal_checkpoint, save_multimodal_checkpoint,
)
from amika_ng.selfmodel.multimodal_io import prepare_audio, prepare_image  # noqa: E402
from amika_ng.selfmodel.multimodal_training import (  # noqa: E402
    evaluate_multimodal, generate_multimodal, train_multimodal,
)

PAD, EOS = 0, 1
PROMPT_IMAGE = "看图主色?"
PROMPT_AUDIO = "听音音高?"
IMAGE_CLASSES = [("红", (1.0, 0.0, 0.0)), ("绿", (0.0, 1.0, 0.0)),
                 ("蓝", (0.0, 0.0, 1.0)), ("黄", (1.0, 1.0, 0.0))]
AUDIO_CLASSES = [("低", 220.0), ("中", 660.0), ("高", 1760.0)]
IMAGE_SIZE = 16
AUDIO_FRAMES = 64
AUDIO_MELS = 8
SAMPLE_RATE = 16000


def build_vocab() -> list[str]:
    chars = []
    for text in [PROMPT_IMAGE, PROMPT_AUDIO] + [x[0] for x in IMAGE_CLASSES] + [x[0] for x in AUDIO_CLASSES]:
        for ch in text:
            if ch not in chars:
                chars.append(ch)
    return ["<pad>", "<eos>"] + chars


def encode_text(text: str, vocab: dict[str, int]) -> list[int]:
    return [vocab[ch] for ch in text]


def _image_sample(rng: np.random.Generator, color: tuple[float, float, float]) -> np.ndarray:
    n = IMAGE_SIZE
    intensity = float(rng.uniform(0.45, 1.0))
    noise = rng.normal(0.0, 0.025, size=(n, n, 3))
    grad = np.linspace(-0.04, 0.04, n)[:, None, None]
    img = np.zeros((n, n, 3), dtype=np.float64)
    for c in range(3):
        img[:, :, c] = color[c] * intensity + grad[:, :, 0] + noise[:, :, c]
    return np.clip(img, 0.0, 1.0)


def _audio_sample(rng: np.random.Generator, freq: float) -> np.ndarray:
    n = int(SAMPLE_RATE * 0.7)
    t = np.arange(n, dtype=np.float64) / SAMPLE_RATE
    amp = float(rng.uniform(0.25, 0.85))
    phase = float(rng.uniform(0.0, 2.0 * np.pi))
    wave = amp * np.sin(2.0 * np.pi * freq * t + phase)
    wave = wave + rng.normal(0.0, 0.015, size=n)
    feats = media.log_mel_spectrogram(wave, sr=SAMPLE_RATE, n_mels=AUDIO_MELS,
                                      n_fft=400, hop_length=160, fmax=4000.0)
    if feats.shape[0] < AUDIO_FRAMES:
        feats = np.pad(feats, ((0, AUDIO_FRAMES - feats.shape[0]), (0, 0)))
    return feats[:AUDIO_FRAMES]


def build_dataset(per_class: int, seed: int, vocab: dict[str, int]) -> dict:
    rng = np.random.default_rng(seed)
    images, audios, texts, targets, kinds, labels = [], [], [], [], [], []
    img_prompt = encode_text(PROMPT_IMAGE, vocab)
    aud_prompt = encode_text(PROMPT_AUDIO, vocab)

    def add(prompt, ans, kind, label, image=None, audio=None):
        seq = prompt + [vocab[ans], EOS]
        texts.append(seq[:-1])
        targets.append(seq[1:])
        kinds.append(kind)
        labels.append(ans)
        images.append(np.zeros((IMAGE_SIZE, IMAGE_SIZE, 3)) if image is None else image)
        audios.append(np.zeros((AUDIO_FRAMES, AUDIO_MELS)) if audio is None else audio)

    for ans, color in IMAGE_CLASSES:
        for _ in range(per_class):
            add(img_prompt, ans, "image", ans, image=_image_sample(rng, color))
    for ans, freq in AUDIO_CLASSES:
        for _ in range(per_class):
            add(aud_prompt, ans, "audio", ans, audio=_audio_sample(rng, freq))
    # 打乱，避免同模态连续堆叠
    order = rng.permutation(len(texts))
    return {
        "text_ids": np.asarray(texts, dtype=np.int64)[order],
        "targets": np.asarray(targets, dtype=np.int64)[order],
        "image": np.asarray(images, dtype=np.float64)[order],
        "audio": np.asarray(audios, dtype=np.float64)[order],
        "kinds": np.asarray(kinds)[order],
        "labels": np.asarray(labels)[order],
    }


def filter_kind(data: dict, kind: str) -> dict:
    mask = data["kinds"] == kind
    return {k: v[mask] for k, v in data.items() if isinstance(v, np.ndarray)}


def make_batches(data: dict, batch: int, *, include_image: bool, include_audio: bool) -> list[dict]:
    out = []
    n = len(data["text_ids"])
    for start in range(0, n, batch):
        end = min(n, start + batch)
        item = {"text_ids": data["text_ids"][start:end], "targets": data["targets"][start:end]}
        if include_image:
            item["image"] = data["image"][start:end]
        if include_audio:
            item["audio"] = data["audio"][start:end]
        out.append(item)
    return out


def corpus_report() -> dict:
    return {
        "corpus": "controlled_multimodal_color_pitch_v1",
        "image_classes": [c[0] for c in IMAGE_CLASSES],
        "audio_classes": [c[0] for c in AUDIO_CLASSES],
        "image_size": [IMAGE_SIZE, IMAGE_SIZE],
        "audio_frames": AUDIO_FRAMES,
        "audio_mels": AUDIO_MELS,
        "note": "受控颜色图/单音音高验证语料；不是大规模真实世界多模态预训练语料",
    }


def _eval_accuracy(model: MultimodalTransformerLM, data: dict, vocab: dict[str, int],
                   vocab_list: list[str]) -> dict:
    """直接按图像/音频分支测分类准确率与文本生成准确率。"""
    model.eval()
    img_prompt = np.asarray([encode_text(PROMPT_IMAGE, vocab)], dtype=np.int64)
    aud_prompt = np.asarray([encode_text(PROMPT_AUDIO, vocab)], dtype=np.int64)
    stats = {"image_correct": 0, "image_total": 0, "audio_correct": 0, "audio_total": 0}
    for i in range(len(data["text_ids"])):
        kind = str(data["kinds"][i])
        label = str(data["labels"][i])
        if kind == "image":
            out = generate_multimodal(model, img_prompt, image=data["image"][i:i + 1],
                                      max_new_tokens=2, temperature=0.0)
            pred = "".join(vocab_list[int(t)] for t in out[0, img_prompt.shape[1]:] if int(t) != EOS)
            stats["image_total"] += 1
            stats["image_correct"] += int(pred[:1] == label)
        else:
            out = generate_multimodal(model, aud_prompt, audio=data["audio"][i:i + 1],
                                      max_new_tokens=2, temperature=0.0)
            pred = "".join(vocab_list[int(t)] for t in out[0, aud_prompt.shape[1]:] if int(t) != EOS)
            stats["audio_total"] += 1
            stats["audio_correct"] += int(pred[:1] == label)
    stats["image_acc"] = stats["image_correct"] / max(1, stats["image_total"])
    stats["audio_acc"] = stats["audio_correct"] / max(1, stats["audio_total"])
    model.train(True)
    return stats


def run(out_dir: str | Path, *, steps: int = 600, batch: int = 16, lr: float = 0.004,
        seed: int = 0, per_class: int = 80) -> dict:
    vocab_list = build_vocab()
    vocab = {ch: i for i, ch in enumerate(vocab_list)}
    train_data = build_dataset(per_class=per_class, seed=seed, vocab=vocab)
    val_data = build_dataset(per_class=max(4, per_class // 4), seed=seed + 101, vocab=vocab)
    # 训练时每个 batch 只带一种模态，避免图像与音频 token 同时挤占序列长度
    img_data = filter_kind(train_data, "image")
    aud_data = filter_kind(train_data, "audio")
    img_batches = make_batches(img_data, batch, include_image=True, include_audio=False)
    aud_batches = make_batches(aud_data, batch, include_image=False, include_audio=True)
    batches = [b for pair in zip(img_batches, aud_batches) for b in pair if b]
    batches.extend(img_batches[len(aud_batches):])
    batches.extend(aud_batches[len(img_batches):])

    model_cfg = {
        "vocab_size": len(vocab_list), "d_model": 64, "num_layers": 2, "num_heads": 4,
        "ffn_dim": 160, "max_seq": 48, "max_image_tokens": 16, "max_audio_tokens": 16,
        "image_channels": 3, "audio_channels": AUDIO_MELS, "dropout": 0.0, "tie_weights": True,
        "encoder_free": False, "patch_unshuffle": 2, "audio_chunk": 640,
    }
    model = MultimodalTransformerLM(**model_cfg, rng=np.random.default_rng(seed))
    params = model.num_parameters()
    before = _eval_accuracy(model, val_data, vocab, vocab_list)
    t0 = time.time()
    hist = train_multimodal(model, batches, steps=steps, lr=lr, weight_decay=0.01, grad_clip=5.0)
    elapsed = time.time() - t0
    after = _eval_accuracy(model, val_data, vocab, vocab_list)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    ckpt = out / "model.npz"
    meta = {
        "name": "QinglongMultimodalV1",
        "format_version": "amika-multimodal-qinglong-v1",
        "params": params, "steps": int(steps), "batch": int(batch), "lr": float(lr),
        "seed": int(seed), "elapsed_s": round(elapsed, 1),
        "first_loss": hist["first_loss"], "last_loss": hist["last_loss"],
        "eval_before": before, "eval_after": after,
        "vocab": vocab_list, "pad_id": PAD, "eos_id": EOS,
        "prompt_image": PROMPT_IMAGE, "prompt_audio": PROMPT_AUDIO,
        "image_answers": [x[0] for x in IMAGE_CLASSES],
        "audio_answers": [x[0] for x in AUDIO_CLASSES],
        "image_size": [IMAGE_SIZE, IMAGE_SIZE], "audio_frames": AUDIO_FRAMES,
        "audio_n_mels": AUDIO_MELS, "sample_rate": SAMPLE_RATE,
        "modalities": ["text", "image", "audio"], "multimodal": True,
        "corpus": corpus_report(),
    }
    save_multimodal_checkpoint(str(ckpt), model, metadata=meta)
    loaded, loaded_meta = load_multimodal_checkpoint(str(ckpt))
    meta["checkpoint_reload_ok"] = loaded.num_parameters() == params
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "train.log").write_text(
        f"steps={steps} params={params} before={before} after={after} elapsed={elapsed:.1f}s\n",
        encoding="utf-8",
    )
    return meta


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "data" / "supermodel_mm"))
    ap.add_argument("--steps", type=int, default=600)
    ap.add_argument("--batch", type=int, default=16)
    ap.add_argument("--lr", type=float, default=0.004)
    ap.add_argument("--seed", type=int, default=20261230)
    ap.add_argument("--per-class", type=int, default=80)
    args = ap.parse_args()
    meta = run(args.out, steps=args.steps, batch=args.batch, lr=args.lr,
               seed=args.seed, per_class=args.per_class)
    print(json.dumps(meta, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()

