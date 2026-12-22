"""Amika 自研多模态对比对齐（图像-文本 / 音频-文本，纯 NumPy 显式反向）。

提供：
  * ``ContrastiveAligner``：模态编码器（``VisionEncoder`` / ``AudioEncoder``）
    与文本 Transformer 编码器分别池化、投影、L2 归一化后计算对称
    InfoNCE 对比损失，并支持显式反向与可学习温度；
  * ``ImageTextAligner`` / ``AudioTextAligner``：固定模态的便捷包装；
  * ``train_contrastive_aligner``：小批量对比学习训练循环；
  * 检查点保存与恢复（含结构配置）。

全部实现只依赖本工程 ``nn`` 与 ``multimodal_core``，不依赖 PyTorch/JAX。
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

import numpy as np

from . import nn
from .multimodal_core import VisionEncoder, AudioEncoder


class TextEncoderForAlignment(nn.Module):
    """文本编码器：Embedding + 位置嵌入 + TransformerBlock + RMSNorm + 掩码均值池化。"""

    def __init__(self, vocab_size: int, d_model: int, num_layers: int = 1,
                 num_heads: int = 2, ffn_dim: int = 64, max_seq: int = 32,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        if d_model % num_heads != 0:
            raise ValueError("d_model 必须能被 num_heads 整除")
        rng = rng or np.random.default_rng(0)
        self.vocab_size, self.d_model = int(vocab_size), int(d_model)
        self.max_seq = int(max_seq)
        self.token_emb = nn.Embedding(self.vocab_size, self.d_model, rng, std=0.02)
        self.pos_emb = nn.Param(rng.normal(0.0, 0.02, size=(self.max_seq, self.d_model)),
                                "pos_emb")
        self.blocks = [nn.TransformerBlock(self.d_model, int(num_heads), int(ffn_dim), rng)
                       for _ in range(int(num_layers))]
        self.ln_f = nn.RMSNorm(self.d_model)
        self._modules = [self.token_emb, *self.blocks, self.ln_f]
        self._cache = None

    def local_parameters(self):
        return [("pos_emb", self.pos_emb)]

    def forward(self, text_ids: np.ndarray, mask: Optional[np.ndarray] = None) -> np.ndarray:
        ids = np.asarray(text_ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        if ids.ndim != 2:
            raise ValueError("text_ids 形状应为 (B,T)")
        b, t = ids.shape
        if t > self.max_seq:
            raise ValueError(f"文本长度 {t} 超过 max_seq={self.max_seq}")
        if mask is None:
            m = np.ones((b, t), dtype=np.float64)
        else:
            m = np.asarray(mask, dtype=np.float64)
            if m.shape != (b, t):
                raise ValueError(f"text_mask 形状应为 {(b, t)}，收到 {m.shape}")
            if np.any(m < 0):
                raise ValueError("text_mask 不能包含负数")
        counts = m.sum(axis=1, keepdims=True)
        if np.any(counts <= 0):
            raise ValueError("text_mask 每行至少需要一个有效 token")
        x = self.token_emb.forward(ids)
        x = x + self.pos_emb.data[:t][None, :, :]
        for blk in self.blocks:
            x = blk.forward(x)
        h = self.ln_f.forward(x)
        pooled = np.sum(h * m[..., None], axis=1) / counts
        self._cache = (ids, m, counts, h.shape)
        return pooled

    def backward(self, dpool: np.ndarray) -> None:
        if self._cache is None:
            raise RuntimeError("forward 尚未调用")
        ids, m, counts, h_shape = self._cache
        dpool = np.asarray(dpool, dtype=np.float64)
        dh = dpool[:, None, :] * m[..., None] / counts[:, :, None]
        dx = self.ln_f.backward(dh)
        for blk in reversed(self.blocks):
            dx = blk.backward(dx)
        t = ids.shape[1]
        self.pos_emb.grad[:t] += dx.sum(axis=0)
        self.token_emb.backward(dx)
        return None


class _VisionEmbeddingEncoder(nn.Module):
    """图像特征图 -> 视觉 token 均值池化 -> 线性投影（用于对比对齐）。"""

    def __init__(self, in_channels: int, d_model: int, embed_dim: int,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.encoder = VisionEncoder(in_channels, d_model, rng)
        self.proj = nn.Linear(d_model, embed_dim, bias=False, rng=rng)
        self._modules = [self.encoder, self.proj]
        self._token_shape = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        tokens = self.encoder.forward(x)
        b, n, d = tokens.shape
        self._token_shape = (b, n, d)
        return self.proj.forward(tokens.mean(axis=1))

    def backward(self, dout: np.ndarray) -> None:
        dpool = self.proj.backward(dout)
        b, n, d = self._token_shape
        dtokens = np.broadcast_to((dpool / float(n))[:, None, :], (b, n, d)).copy()
        self.encoder.backward(dtokens)
        return None


class _AudioEmbeddingEncoder(nn.Module):
    """音频特征序列 -> 音频 token 均值池化 -> 线性投影（用于对比对齐）。"""

    def __init__(self, in_channels: int, d_model: int, embed_dim: int,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.encoder = AudioEncoder(in_channels, d_model, rng)
        self.proj = nn.Linear(d_model, embed_dim, bias=False, rng=rng)
        self._modules = [self.encoder, self.proj]
        self._token_shape = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        tokens = self.encoder.forward(x)
        b, n, d = tokens.shape
        self._token_shape = (b, n, d)
        return self.proj.forward(tokens.mean(axis=1))

    def backward(self, dout: np.ndarray) -> None:
        dpool = self.proj.backward(dout)
        b, n, d = self._token_shape
        dtokens = np.broadcast_to((dpool / float(n))[:, None, :], (b, n, d)).copy()
        self.encoder.backward(dtokens)
        return None


class ContrastiveAligner(nn.Module):
    """模态-文本双塔对比对齐模型（对称 InfoNCE，可学习温度）。"""

    MODALITIES = ("image", "audio")

    def __init__(self, modality: str = "image", vocab_size: int = 32,
                 d_model: int = 16, num_layers: int = 1, num_heads: int = 2,
                 ffn_dim: int = 32, max_seq: int = 32, image_channels: int = 3,
                 audio_channels: int = 1, embed_dim: int = 8,
                 init_temperature: float = 0.07,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        if modality not in self.MODALITIES:
            raise ValueError(f"modality 仅支持 {self.MODALITIES}，收到 {modality!r}")
        if int(embed_dim) < 1:
            raise ValueError("embed_dim 必须为正整数")
        if float(init_temperature) <= 0:
            raise ValueError("init_temperature 必须为正数")
        self.modality = modality
        self.vocab_size = int(vocab_size)
        self.d_model = int(d_model)
        self.num_layers = int(num_layers)
        self.num_heads = int(num_heads)
        self.ffn_dim = int(ffn_dim)
        self.max_seq = int(max_seq)
        self.image_channels = int(image_channels)
        self.audio_channels = int(audio_channels)
        self.embed_dim = int(embed_dim)
        self.init_temperature = float(init_temperature)
        rng = rng or np.random.default_rng(0)

        self.text_encoder = TextEncoderForAlignment(
            self.vocab_size, self.d_model, num_layers=self.num_layers,
            num_heads=self.num_heads, ffn_dim=self.ffn_dim,
            max_seq=self.max_seq, rng=rng)
        if modality == "image":
            self.mod_encoder = _VisionEmbeddingEncoder(
                self.image_channels, self.d_model, self.embed_dim, rng)
        else:
            self.mod_encoder = _AudioEmbeddingEncoder(
                self.audio_channels, self.d_model, self.embed_dim, rng)
        self.text_proj = nn.Linear(self.d_model, self.embed_dim, bias=False, rng=rng)
        self.logit_scale = nn.Param(
            np.array([np.log(1.0 / self.init_temperature)], dtype=np.float64),
            "logit_scale")
        self._modules = [self.text_encoder, self.mod_encoder, self.text_proj]
        self._cache = None

    def local_parameters(self):
        return [("logit_scale", self.logit_scale)]

    def config_dict(self) -> dict:
        return {
            "modality": self.modality, "vocab_size": self.vocab_size,
            "d_model": self.d_model, "num_layers": self.num_layers,
            "num_heads": self.num_heads, "ffn_dim": self.ffn_dim,
            "max_seq": self.max_seq, "image_channels": self.image_channels,
            "audio_channels": self.audio_channels, "embed_dim": self.embed_dim,
            "init_temperature": self.init_temperature,
        }

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    @staticmethod
    def _l2_normalize(p: np.ndarray):
        norm = np.sqrt(np.sum(p * p, axis=-1, keepdims=True) + 1e-12)
        return p / norm, norm

    @staticmethod
    def _l2_backward(dz: np.ndarray, z: np.ndarray, norm: np.ndarray) -> np.ndarray:
        return (dz - z * np.sum(dz * z, axis=-1, keepdims=True)) / norm

    def _resolve_modality_input(self, modality_input=None, image=None, audio=None):
        if modality_input is None:
            modality_input = image if self.modality == "image" else audio
        if modality_input is None:
            raise ValueError(f"{self.modality} 模态需要提供 image/audio 输入")
        return np.asarray(modality_input, dtype=np.float64)

    def _scale(self):
        raw = float(self.logit_scale.data[0])
        clipped = float(np.clip(raw, -5.0, 5.0))
        return float(np.exp(clipped)), (abs(raw) < 5.0)

    def forward(self, text_ids: np.ndarray, modality_input=None, *,
                image: Optional[np.ndarray] = None,
                audio: Optional[np.ndarray] = None,
                text_mask: Optional[np.ndarray] = None) -> float:
        """计算对称 InfoNCE 损失（标量）；随后调用 ``backward(1.0)``。"""
        mod = self._resolve_modality_input(modality_input, image, audio)
        text_raw = self.text_encoder.forward(text_ids, mask=text_mask)
        text_p = self.text_proj.forward(text_raw)
        mod_p = self.mod_encoder.forward(mod)
        tz, tn = self._l2_normalize(text_p)
        mz, mn = self._l2_normalize(mod_p)
        scale, unclipped = self._scale()
        scores = mz @ tz.T
        logits = scores * scale
        labels = np.arange(logits.shape[0], dtype=np.int64)
        loss_mod, dlogits_mod = nn.softmax_cross_entropy(logits, labels)
        loss_txt, dlogits_txt = nn.softmax_cross_entropy(logits.T, labels)
        loss = 0.5 * (loss_mod + loss_txt)
        self._cache = (tz, tn, mz, mn, scores, scale, unclipped,
                       dlogits_mod, dlogits_txt)
        return float(loss)

    def __call__(self, *args, **kwargs):
        return self.forward(*args, **kwargs)

    def backward(self, dout=1.0) -> None:
        if self._cache is None:
            raise RuntimeError("forward 尚未调用")
        (tz, tn, mz, mn, scores, scale, unclipped,
         dlogits_mod, dlogits_txt) = self._cache
        factor = float(np.asarray(dout, dtype=np.float64).reshape(-1)[0])
        dlogits = 0.5 * (dlogits_mod + dlogits_txt.T) * factor
        if unclipped:
            self.logit_scale.grad += np.sum(dlogits * (scores * scale)).reshape(1)
        dscores = dlogits * scale
        dmz = dscores @ tz
        dtz = dscores.T @ mz
        dmod_p = self._l2_backward(dmz, mz, mn)
        dtext_p = self._l2_backward(dtz, tz, tn)
        dtext_raw = self.text_proj.backward(dtext_p)
        self.text_encoder.backward(dtext_raw)
        self.mod_encoder.backward(dmod_p)
        return None

    # ---- 推理编码与相似度 ----
    def encode_text(self, text_ids: np.ndarray,
                    text_mask: Optional[np.ndarray] = None) -> np.ndarray:
        p = self.text_proj.forward(self.text_encoder.forward(text_ids, mask=text_mask))
        return self._l2_normalize(p)[0]

    def encode_image(self, image: np.ndarray) -> np.ndarray:
        if self.modality != "image":
            raise ValueError("当前对齐模型不是 image 模态")
        p = self.mod_encoder.forward(np.asarray(image, dtype=np.float64))
        return self._l2_normalize(p)[0]

    def encode_audio(self, audio: np.ndarray) -> np.ndarray:
        if self.modality != "audio":
            raise ValueError("当前对齐模型不是 audio 模态")
        p = self.mod_encoder.forward(np.asarray(audio, dtype=np.float64))
        return self._l2_normalize(p)[0]

    def similarity(self, text_ids: np.ndarray, modality_input=None, *,
                   image: Optional[np.ndarray] = None,
                   audio: Optional[np.ndarray] = None,
                   text_mask: Optional[np.ndarray] = None) -> np.ndarray:
        """返回余弦相似度矩阵，形状 ``(B_mod, B_text)``。"""
        mod = self._resolve_modality_input(modality_input, image, audio)
        tz = self.encode_text(text_ids, text_mask=text_mask)
        if self.modality == "image":
            mz = self.encode_image(mod)
        else:
            mz = self.encode_audio(mod)
        return mz @ tz.T

    def retrieval_indices(self, text_ids: np.ndarray, modality_input=None, *,
                          image: Optional[np.ndarray] = None,
                          audio: Optional[np.ndarray] = None,
                          text_mask: Optional[np.ndarray] = None) -> np.ndarray:
        """按模态查询为每个文本返回相似度从高到低的模态索引。"""
        sim = self.similarity(text_ids, modality_input, image=image, audio=audio,
                              text_mask=text_mask)
        return np.argsort(-sim, axis=0)


class ImageTextAligner(ContrastiveAligner):
    def __init__(self, vocab_size: int, d_model: int = 16, num_layers: int = 1,
                 num_heads: int = 2, ffn_dim: int = 32, max_seq: int = 32,
                 image_channels: int = 3, embed_dim: int = 8,
                 init_temperature: float = 0.07,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__("image", vocab_size, d_model=d_model,
                         num_layers=num_layers, num_heads=num_heads,
                         ffn_dim=ffn_dim, max_seq=max_seq,
                         image_channels=image_channels, embed_dim=embed_dim,
                         init_temperature=init_temperature, rng=rng)


class AudioTextAligner(ContrastiveAligner):
    def __init__(self, vocab_size: int, d_model: int = 16, num_layers: int = 1,
                 num_heads: int = 2, ffn_dim: int = 32, max_seq: int = 32,
                 audio_channels: int = 1, embed_dim: int = 8,
                 init_temperature: float = 0.07,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__("audio", vocab_size, d_model=d_model,
                         num_layers=num_layers, num_heads=num_heads,
                         ffn_dim=ffn_dim, max_seq=max_seq,
                         audio_channels=audio_channels, embed_dim=embed_dim,
                         init_temperature=init_temperature, rng=rng)


def train_contrastive_aligner(model: ContrastiveAligner, batches,
                              steps: Optional[int] = None, lr: float = 1e-3,
                              weight_decay: float = 0.01,
                              grad_clip: float = 5.0) -> Dict:
    """对比对齐小批量训练循环；batches 为包含 text_ids 与 image/audio 的字典序列。"""
    batches = list(batches)
    if not batches:
        raise ValueError("batches 不能为空")
    total_steps = len(batches) if steps is None else int(steps)
    if total_steps < 1:
        raise ValueError("steps 必须为正整数")
    opt = nn.AdamW(model, lr=lr, weight_decay=weight_decay)
    losses = []
    for step in range(total_steps):
        batch = batches[step % len(batches)]
        if not isinstance(batch, dict) or "text_ids" not in batch:
            raise ValueError("每个 batch 必须是包含 text_ids 的字典")
        opt.zero_grad()
        loss = model.forward(
            batch["text_ids"],
            image=batch.get("image") if model.modality == "image" else None,
            audio=batch.get("audio") if model.modality == "audio" else None,
            text_mask=batch.get("text_mask"),
        )
        model.backward(1.0)
        nn.clip_grad_norm([p for _, p in model.parameters()], grad_clip)
        opt.step()
        losses.append(float(loss))
    return {"losses": losses, "first_loss": losses[0], "last_loss": losses[-1],
            "steps": total_steps}


def save_aligner_checkpoint(path: str, model: ContrastiveAligner,
                            metadata: Optional[dict] = None) -> str:
    meta = {"format": "amika-contrastive-aligner-v1",
            "aligner_config": model.config_dict()}
    if metadata:
        meta.update(metadata)
    return nn.save_checkpoint(path, model, metadata=meta)


def load_aligner_checkpoint(path: str, strict: bool = True
                            ) -> Tuple[ContrastiveAligner, Dict]:
    state, meta = nn.load_checkpoint(path, None, strict=False)
    cfg = dict(meta.get("aligner_config") or {})
    if not cfg:
        raise ValueError("检查点缺少 aligner_config，无法恢复对比对齐模型")
    model = ContrastiveAligner(**cfg)
    nn.load_state_dict(model, state, strict=strict)
    return model, meta


__all__ = [
    "TextEncoderForAlignment", "ContrastiveAligner", "ImageTextAligner",
    "AudioTextAligner", "train_contrastive_aligner",
    "save_aligner_checkpoint", "load_aligner_checkpoint",
]