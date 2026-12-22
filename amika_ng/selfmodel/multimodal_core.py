"""Amika 自研 NumPy 多模态主核心：文本 + 图像 + 音频统一 token 序列。

结构：
  * VisionEncoder：Conv2D -> GELU -> Conv2D -> GELU -> 展平为图像 token；
  * AudioEncoder：Conv1D -> GELU -> Conv1D -> GELU -> 音频 token 序列；
  * 三种模态分别加位置嵌入与模态类型嵌入（文本=0，图像=1，音频=2）；
  * 按 图像 -> 音频 -> 文本 拼接成统一序列，送入共用因果 TransformerBlock；
  * 输出 vocab logits，训练时仅对文本位置计算交叉熵，图像/音频编码器一起反向；
  * 支持纯文本、纯图像、纯音频、任意组合，以及条件文本生成；
  * 检查点保存结构配置，可一键恢复。

全部前向/反向均为手写 NumPy 实现，不依赖 PyTorch/JAX。
"""
from __future__ import annotations

from typing import Dict, Optional, Tuple

import numpy as np

from . import nn
from .mm_lite import ChunkProjectorAudio, PatchProjectorVision


class VisionEncoder(nn.Module):
    """图像特征图 (B,H,W,C_in) -> 图像 token 序列 (B,N,D)。"""

    def __init__(self, in_channels: int, d_model: int,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.in_channels, self.d_model = int(in_channels), int(d_model)
        self.conv1 = nn.Conv2D(in_channels, d_model, kernel_size=3, stride=2, padding=1, rng=rng)
        self.act1 = nn.GELU()
        self.conv2 = nn.Conv2D(d_model, d_model, kernel_size=3, stride=2, padding=1, rng=rng)
        self.act2 = nn.GELU()
        self._modules = [self.conv1, self.act1, self.conv2, self.act2]
        self._feat_shape = None

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        h = self.act1.forward(self.conv1.forward(x))
        h = self.act2.forward(self.conv2.forward(h))
        b, hh, ww, d = h.shape
        self._feat_shape = (b, hh, ww, d)
        return h.reshape(b, hh * ww, d)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        b, hh, ww, d = self._feat_shape
        dh = np.asarray(dout, dtype=np.float64).reshape(b, hh, ww, d)
        dh = self.conv2.backward(self.act2.backward(dh))
        return self.conv1.backward(self.act1.backward(dh))


class AudioEncoder(nn.Module):
    """音频特征 (B,T,C_in) -> 音频 token 序列 (B,N,D)。"""

    def __init__(self, in_channels: int, d_model: int,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.in_channels, self.d_model = int(in_channels), int(d_model)
        self.conv1 = nn.Conv1D(in_channels, d_model, kernel_size=3, stride=2, padding=1, rng=rng)
        self.act1 = nn.GELU()
        self.conv2 = nn.Conv1D(d_model, d_model, kernel_size=3, stride=2, padding=1, rng=rng)
        self.act2 = nn.GELU()
        self._modules = [self.conv1, self.act1, self.conv2, self.act2]

    def forward(self, x: np.ndarray) -> np.ndarray:
        x = np.asarray(x, dtype=np.float64)
        h = self.act1.forward(self.conv1.forward(x))
        h = self.act2.forward(self.conv2.forward(h))
        return h

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dh = self.conv2.backward(self.act2.backward(dout))
        return self.conv1.backward(self.act1.backward(dh))


class MultimodalTransformerLM(nn.Module):
    """文本 + 图像 + 音频统一 token 的自研 Decoder-only 多模态语言模型。"""

    MODALITY_TEXT = 0
    MODALITY_IMAGE = 1
    MODALITY_AUDIO = 2

    def __init__(self, vocab_size: int, d_model: int = 64, num_layers: int = 2,
                 num_heads: int = 4, ffn_dim: int = 160, max_seq: int = 128,
                 max_image_tokens: int = 64, max_audio_tokens: int = 64,
                 image_channels: int = 3, audio_channels: int = 1,
                 dropout: float = 0.0, tie_weights: bool = True,
                 encoder_free: bool = False, patch_unshuffle: int = 2,
                 audio_chunk: int = 640,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.vocab_size, self.d_model = int(vocab_size), int(d_model)
        self.num_layers, self.num_heads = int(num_layers), int(num_heads)
        self.ffn_dim, self.max_seq = int(ffn_dim), int(max_seq)
        self.max_image_tokens = int(max_image_tokens)
        self.max_audio_tokens = int(max_audio_tokens)
        self.image_channels, self.audio_channels = int(image_channels), int(audio_channels)
        self.dropout_rate = float(dropout)
        self.tie_weights = bool(tie_weights)
        self.encoder_free = bool(encoder_free)
        self.patch_unshuffle = int(patch_unshuffle)
        self.audio_chunk = int(audio_chunk)

        self.token_emb = nn.Embedding(vocab_size, d_model, rng, std=0.02)
        if self.encoder_free:
            self.vision = PatchProjectorVision(image_channels, d_model,
                                               unshuffle=self.patch_unshuffle,
                                               max_tokens=self.max_image_tokens, rng=rng)
            self.audio = ChunkProjectorAudio(audio_channels, d_model,
                                             chunk=self.audio_chunk, rng=rng)
        else:
            self.vision = VisionEncoder(image_channels, d_model, rng)
            self.audio = AudioEncoder(audio_channels, d_model, rng)
        self.blocks = [nn.TransformerBlock(d_model, num_heads, ffn_dim, rng)
                       for _ in range(num_layers)]
        self.ln_f = nn.RMSNorm(d_model)
        self.drop = nn.Dropout(dropout, rng)

        self.text_pos_emb = nn.Param(rng.normal(0.0, 0.02, size=(max_seq, d_model)), "text_pos_emb")
        self.image_pos_emb = nn.Param(rng.normal(0.0, 0.02, size=(max_image_tokens, d_model)),
                                      "image_pos_emb")
        self.audio_pos_emb = nn.Param(rng.normal(0.0, 0.02, size=(max_audio_tokens, d_model)),
                                      "audio_pos_emb")
        self.modality_emb = nn.Param(rng.normal(0.0, 0.02, size=(3, d_model)), "modality_emb")
        self.head = None if tie_weights else nn.Param(
            nn.xavier_uniform((d_model, vocab_size), rng), "head")

        self._modules = [self.token_emb, self.vision, self.audio, *self.blocks, self.ln_f, self.drop]
        self._cache = None
        self._layout = None

    # ---- 配置与参数 ----
    def local_parameters(self):
        out = [
            ("text_pos_emb", self.text_pos_emb),
            ("image_pos_emb", self.image_pos_emb),
            ("audio_pos_emb", self.audio_pos_emb),
            ("modality_emb", self.modality_emb),
        ]
        if self.head is not None:
            out.append(("head", self.head))
        return out

    def config_dict(self) -> dict:
        return {
            "vocab_size": self.vocab_size, "d_model": self.d_model,
            "num_layers": self.num_layers, "num_heads": self.num_heads,
            "ffn_dim": self.ffn_dim, "max_seq": self.max_seq,
            "max_image_tokens": self.max_image_tokens,
            "max_audio_tokens": self.max_audio_tokens,
            "image_channels": self.image_channels,
            "audio_channels": self.audio_channels,
            "dropout": self.dropout_rate, "tie_weights": self.tie_weights,
            "encoder_free": self.encoder_free, "patch_unshuffle": self.patch_unshuffle,
            "audio_chunk": self.audio_chunk,
        }

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    # ---- 前向 ----
    def forward(self, text_ids: Optional[np.ndarray] = None,
                image: Optional[np.ndarray] = None,
                audio: Optional[np.ndarray] = None,
                image_tokens: Optional[np.ndarray] = None,
                audio_tokens: Optional[np.ndarray] = None,
                return_hidden: bool = False) -> np.ndarray:
        if (text_ids is None and image is None and audio is None
                and image_tokens is None and audio_tokens is None):
            raise ValueError("text_ids / image / audio / image_tokens / audio_tokens 至少提供一个")
        if image is not None and image_tokens is not None:
            raise ValueError("image 与 image_tokens 只能提供一种")
        if audio is not None and audio_tokens is not None:
            raise ValueError("audio 与 audio_tokens 只能提供一种")
        batch_sizes = []
        if text_ids is not None:
            text_ids = np.asarray(text_ids, dtype=np.int64)
            if text_ids.ndim == 1:
                text_ids = text_ids[None, :]
            if text_ids.ndim != 2:
                raise ValueError("text_ids 形状应为 (B,T)")
            batch_sizes.append(text_ids.shape[0])
        if image is not None:
            image = np.asarray(image, dtype=np.float64)
            if image.ndim != 4:
                raise ValueError("image 形状应为 (B,H,W,C)")
            batch_sizes.append(image.shape[0])
        if audio is not None:
            audio = np.asarray(audio, dtype=np.float64)
            if audio.ndim != 3:
                raise ValueError("audio 形状应为 (B,T,C)")
            batch_sizes.append(audio.shape[0])
        if image_tokens is not None:
            image_tokens = np.asarray(image_tokens, dtype=np.float64)
            if image_tokens.ndim != 3 or image_tokens.shape[2] != self.d_model:
                raise ValueError("image_tokens 形状应为 (B,N,d_model)")
            batch_sizes.append(image_tokens.shape[0])
        if audio_tokens is not None:
            audio_tokens = np.asarray(audio_tokens, dtype=np.float64)
            if audio_tokens.ndim != 3 or audio_tokens.shape[2] != self.d_model:
                raise ValueError("audio_tokens 形状应为 (B,N,d_model)")
            batch_sizes.append(audio_tokens.shape[0])
        if len(set(batch_sizes)) != 1:
            raise ValueError(f"各模态 batch 不一致: {batch_sizes}")
        bsz = batch_sizes[0]

        segments = []
        n_img = n_aud = n_txt = 0
        used_vision = image is not None
        used_audio = audio is not None
        if image is not None:
            img_tokens = self.vision.forward(image)
        elif image_tokens is not None:
            img_tokens = image_tokens
        else:
            img_tokens = None
        if img_tokens is not None:
            n_img = img_tokens.shape[1]
            if n_img > self.max_image_tokens:
                raise ValueError(f"图像 token 数 {n_img} 超过 max_image_tokens={self.max_image_tokens}")
            img_tokens = (img_tokens + self.image_pos_emb.data[:n_img][None, :, :]
                          + self.modality_emb.data[self.MODALITY_IMAGE][None, None, :])
            segments.append(img_tokens)
        if audio is not None:
            aud_tokens = self.audio.forward(audio)
        elif audio_tokens is not None:
            aud_tokens = audio_tokens
        else:
            aud_tokens = None
        if aud_tokens is not None:
            n_aud = aud_tokens.shape[1]
            if n_aud > self.max_audio_tokens:
                raise ValueError(f"音频 token 数 {n_aud} 超过 max_audio_tokens={self.max_audio_tokens}")
            aud_tokens = (aud_tokens + self.audio_pos_emb.data[:n_aud][None, :, :]
                          + self.modality_emb.data[self.MODALITY_AUDIO][None, None, :])
            segments.append(aud_tokens)
        if text_ids is not None:
            n_txt = text_ids.shape[1]
            if n_txt > self.max_seq:
                raise ValueError(f"文本长度 {n_txt} 超过 max_seq={self.max_seq}")
            tok = self.token_emb.forward(text_ids)
            tok = (tok + self.text_pos_emb.data[:n_txt][None, :, :]
                   + self.modality_emb.data[self.MODALITY_TEXT][None, None, :])
            segments.append(tok)

        x = segments[0] if len(segments) == 1 else np.concatenate(segments, axis=1)
        total = x.shape[1]
        if total > self.max_seq:
            raise ValueError(f"统一序列长度 {total} 超过 max_seq={self.max_seq}")
        x = self.drop.forward(x)
        for blk in self.blocks:
            x = blk.forward(x)
        h = self.ln_f.forward(x)
        W = self.token_emb.W.data.T if self.tie_weights else self.head.data
        logits = h @ W
        self._last_hidden = h
        self._cache = (text_ids, n_img, n_aud, n_txt, h.shape, h, used_vision, used_audio)
        self._layout = {
            "batch": bsz,
            "image": (0, n_img),
            "audio": (n_img, n_img + n_aud),
            "text": (n_img + n_aud, n_img + n_aud + n_txt),
            "total": total,
        }
        return h if return_hidden else logits

    def encode(self, text_ids: Optional[np.ndarray] = None,
               image: Optional[np.ndarray] = None,
               audio: Optional[np.ndarray] = None,
               image_tokens: Optional[np.ndarray] = None,
               audio_tokens: Optional[np.ndarray] = None) -> np.ndarray:
        """返回统一序列最后一层隐藏状态 ``(B, total_tokens, d_model)``（推理/特征用）。"""
        return self.forward(text_ids=text_ids, image=image, audio=audio,
                            image_tokens=image_tokens, audio_tokens=audio_tokens,
                            return_hidden=True)

    def last_hidden(self) -> np.ndarray:
        """返回最近一次 forward 的最后一层隐藏状态。"""
        if self._cache is None:
            raise RuntimeError("需要先调用 forward")
        return self._last_hidden

    # ---- 反向 ----
    def backward(self, dout: np.ndarray) -> None:
        text_ids, n_img, n_aud, n_txt, h_shape, h, used_vision, used_audio = self._cache
        dout = np.asarray(dout, dtype=np.float64).reshape(-1, self.vocab_size)
        h_flat = h.reshape(-1, self.d_model)
        if self.tie_weights:
            self.token_emb.W.grad += dout.T @ h_flat
            dh = dout @ self.token_emb.W.data
        else:
            self.head.grad += h_flat.T @ dout
            dh = dout @ self.head.data.T
        dx = self.ln_f.backward(dh.reshape(h_shape))
        for blk in reversed(self.blocks):
            dx = blk.backward(dx)
        dx = self.drop.backward(dx)

        pos = 0
        if n_img > 0:
            dimg = dx[:, pos:pos + n_img, :]
            self.image_pos_emb.grad[:n_img] += dimg.sum(axis=0)
            self.modality_emb.grad[self.MODALITY_IMAGE] += dimg.sum(axis=(0, 1))
            if used_vision:
                self.vision.backward(dimg)
            pos += n_img
        if n_aud > 0:
            daud = dx[:, pos:pos + n_aud, :]
            self.audio_pos_emb.grad[:n_aud] += daud.sum(axis=0)
            self.modality_emb.grad[self.MODALITY_AUDIO] += daud.sum(axis=(0, 1))
            if used_audio:
                self.audio.backward(daud)
            pos += n_aud
        if n_txt > 0:
            dtxt = dx[:, pos:pos + n_txt, :]
            self.text_pos_emb.grad[:n_txt] += dtxt.sum(axis=0)
            self.modality_emb.grad[self.MODALITY_TEXT] += dtxt.sum(axis=(0, 1))
            np.add.at(self.token_emb.W.grad, text_ids.reshape(-1),
                      dtxt.reshape(-1, self.d_model))
        return None

    # ---- 文本位置切片 ----
    def text_slice(self) -> slice:
        if self._layout is None:
            raise RuntimeError("需要先调用 forward")
        start, end = self._layout["text"]
        return slice(start, end)

    def text_logits(self, logits: np.ndarray) -> np.ndarray:
        return logits[:, self.text_slice(), :]

    # ---- 条件文本生成 ----
    def generate_text(self, prompt_ids: np.ndarray, image: Optional[np.ndarray] = None,
                      audio: Optional[np.ndarray] = None, max_new_tokens: int = 16,
                      temperature: float = 1.0, top_k: Optional[int] = None,
                      rng: Optional[np.random.Generator] = None) -> np.ndarray:
        prompt = np.asarray(prompt_ids, dtype=np.int64)
        squeeze = prompt.ndim == 1
        if squeeze:
            prompt = prompt[None, :]
        rng = rng or np.random.default_rng(0)
        out = prompt.copy()
        for _ in range(int(max_new_tokens)):
            logits = self.forward(text_ids=out, image=image, audio=audio)
            txt_logits = self.text_logits(logits)[:, -1, :]
            nxt = np.zeros(out.shape[0], dtype=np.int64)
            for b in range(out.shape[0]):
                row = txt_logits[b].astype(np.float64, copy=True)
                if top_k is not None and 0 < top_k < row.shape[0]:
                    keep = np.argpartition(row, -top_k)[-top_k:]
                    mask = np.full(row.shape, True)
                    mask[keep] = False
                    row[mask] = -1e30
                if temperature <= 0:
                    nxt[b] = int(np.argmax(row))
                else:
                    row = row / float(temperature)
                    row -= row.max()
                    p = np.exp(row)
                    p /= p.sum()
                    nxt[b] = int(rng.choice(row.shape[0], p=p))
            out = np.concatenate([out, nxt[:, None]], axis=1)
        return out[0] if squeeze else out

    # ---- 多模态训练辅助 ----
    def text_loss(self, logits: np.ndarray, targets: np.ndarray) -> Tuple[float, np.ndarray]:
        """只对文本位置计算交叉熵；返回 (loss, 完整序列 dlogits)。"""
        tl = self.text_logits(logits)
        loss, dtl = nn.softmax_cross_entropy(tl, targets)
        dlogits = np.zeros_like(logits, dtype=np.float64)
        dlogits[:, self.text_slice(), :] = dtl
        return loss, dlogits


def save_multimodal_checkpoint(path: str, model: MultimodalTransformerLM,
                               metadata: Optional[dict] = None) -> str:
    """保存多模态模型参数 + 结构配置 + 元信息。"""
    meta = {"format": "amika-multimodal-npz-v1",
            "multimodal_config": model.config_dict()}
    if metadata:
        meta.update(metadata)
    return nn.save_checkpoint(path, model, metadata=meta)


def load_multimodal_checkpoint(path: str, strict: bool = True
                               ) -> Tuple[MultimodalTransformerLM, Dict]:
    """从检查点恢复多模态模型与元信息。"""
    state, meta = nn.load_checkpoint(path, None, strict=False)
    cfg = dict(meta.get("multimodal_config") or {})
    if not cfg:
        raise ValueError("检查点缺少 multimodal_config，无法恢复多模态模型结构")
    model = MultimodalTransformerLM(**cfg)
    nn.load_state_dict(model, state, strict=strict)
    return model, meta


__all__ = [
    "VisionEncoder", "AudioEncoder", "MultimodalTransformerLM",
    "save_multimodal_checkpoint", "load_multimodal_checkpoint",
]