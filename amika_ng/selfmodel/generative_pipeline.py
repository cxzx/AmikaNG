"""Amika 自研图像/视频生成训练与推理管线（纯 NumPy，显式反向）。

把原始图像 -> 自研 ImageEncoder -> 视觉 token -> 自研 ImageDecoder -> 重建图像串成闭环：
  * ImageEncoder：Conv2D(stride=2) x2 -> 视觉 token (B,N,D)；
  * ImageAutoencoder：编码 + 解码 + MSE 训练 + AdamW + 梯度裁剪 + 检查点保存/加载；
  * TextToImageModel：文本 token -> 因果 Transformer -> 视觉 token -> ImageDecoder；
  * AudioAutoencoder：log-mel -> AudioEncoder -> 音频 token -> AudioDecoder -> log-mel，
    再经 mel 伪逆 + Griffin-Lim 重建波形并写 WAV；
  * train_decoder：通用 ImageDecoder / VideoDecoder 监督训练器；
  * decode_tokens_to_png / decode_video_tokens_to_gif：解码 token 并直接保存 PNG / 动画 GIF。

全部模块均为手写 NumPy 前向/反向，不依赖 PyTorch/JAX/Pillow/OpenCV。
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np

from . import nn
from . import media
from .generative_decoders import ImageDecoder, VideoDecoder, AudioDecoder
from .multimodal_core import AudioEncoder


class ImageEncoder(nn.Module):
    """图像 (B,H,W,C_in) -> 视觉 token 序列 (B,N,D)，两次 stride=2 卷积使网格为 H/4 x W/4。"""

    def __init__(self, in_channels: int = 3, d_model: int = 16,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.in_channels, self.d_model = int(in_channels), int(d_model)
        self.conv1 = nn.Conv2D(self.in_channels, self.d_model, kernel_size=3, stride=2,
                               padding=1, rng=rng)
        self.act1 = nn.GELU()
        self.conv2 = nn.Conv2D(self.d_model, self.d_model, kernel_size=3, stride=2,
                               padding=1, rng=rng)
        self.act2 = nn.GELU()
        self._modules = [self.conv1, self.act1, self.conv2, self.act2]
        self._feat_shape = None

    def forward(self, image: np.ndarray) -> np.ndarray:
        x = np.asarray(image, dtype=np.float64)
        if x.ndim != 4 or x.shape[3] != self.in_channels:
            raise ValueError(f"image 形状应为 (B,H,W,{self.in_channels})，实际 {x.shape}")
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


class ImageAutoencoder(nn.Module):
    """自研图像自编码器：图像 -> 视觉 token -> 重建图像，支持端到端显式反向训练。"""

    def __init__(self, image_size: Tuple[int, int] = (8, 8), in_channels: int = 3,
                 d_model: int = 8, hidden_dim: Optional[int] = None,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.image_size = (int(image_size[0]), int(image_size[1]))
        if self.image_size[0] < 4 or self.image_size[1] < 4:
            raise ValueError("image_size 至少为 4x4")
        if self.image_size[0] % 4 != 0 or self.image_size[1] % 4 != 0:
            raise ValueError("image_size 的高宽必须是 4 的倍数")
        self.in_channels = int(in_channels)
        self.d_model = int(d_model)
        self.hidden_dim = int(hidden_dim or max(d_model, in_channels))
        self.grid_size = (self.image_size[0] // 4, self.image_size[1] // 4)
        self.scale = 4
        self.encoder = ImageEncoder(in_channels, d_model, rng)
        self.decoder = ImageDecoder(d_model, self.grid_size, out_channels=in_channels,
                                    hidden_dim=self.hidden_dim, scale=self.scale,
                                    output_activation="sigmoid", rng=rng)
        self._modules = [self.encoder, self.decoder]
        self._last_tokens = None

    def config_dict(self) -> dict:
        return {
            "image_size": list(self.image_size),
            "in_channels": self.in_channels,
            "d_model": self.d_model,
            "hidden_dim": self.hidden_dim,
        }

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    def _check_image(self, image: np.ndarray) -> np.ndarray:
        x = np.asarray(image, dtype=np.float64)
        if x.ndim != 4 or x.shape[3] != self.in_channels:
            raise ValueError(f"image 形状应为 (B,H,W,{self.in_channels})，实际 {x.shape}")
        if tuple(x.shape[1:3]) != self.image_size:
            raise ValueError(f"image 尺寸应为 {self.image_size}，实际 {tuple(x.shape[1:3])}")
        return x

    def encode(self, image: np.ndarray) -> np.ndarray:
        return self.encoder.forward(self._check_image(image))

    def decode(self, tokens: np.ndarray, to_uint8: bool = False) -> np.ndarray:
        if to_uint8:
            return self.decoder.decode_image(tokens, to_uint8=True)
        return self.decoder.forward(tokens)

    def forward(self, image: np.ndarray) -> np.ndarray:
        x = self._check_image(image)
        tokens = self.encoder.forward(x)
        self._last_tokens = tokens
        return self.decoder.forward(tokens)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        dtokens = self.decoder.backward(dout)
        return self.encoder.backward(dtokens)

    def reconstruct(self, image: np.ndarray, to_uint8: bool = False) -> np.ndarray:
        out = self.forward(image)
        if not to_uint8:
            return out
        return np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)

    def fit(self, images: np.ndarray, steps: int = 50, lr: float = 1e-2,
            grad_clip: float = 1.0) -> List[float]:
        """端到端重建训练，返回每步 MSE 损失列表。"""
        x = self._check_image(images)
        if np.max(x) > 1.5:
            x = x / 255.0
        x = np.clip(x, 0.0, 1.0)
        opt = nn.AdamW(self, lr=lr, weight_decay=0.0)
        history: List[float] = []
        self.train(True)
        for _ in range(int(steps)):
            opt.zero_grad()
            pred = self.forward(x)
            loss, dout = nn.mse_loss(pred, x)
            self.backward(dout)
            if grad_clip is not None and grad_clip > 0:
                nn.clip_grad_norm([p for _, p in self.parameters()], grad_clip)
            opt.step()
            history.append(float(loss))
        return history


def save_image_autoencoder_checkpoint(path: str, model: ImageAutoencoder,
                                      metadata: Optional[dict] = None) -> str:
    meta = {"format": "amika-image-autoencoder-v1",
            "image_autoencoder_config": model.config_dict()}
    if metadata:
        meta.update(metadata)
    return nn.save_checkpoint(path, model, metadata=meta)


def load_image_autoencoder_checkpoint(path: str, strict: bool = True
                                      ) -> Tuple[ImageAutoencoder, Dict]:
    state, meta = nn.load_checkpoint(path, None, strict=False)
    cfg = dict(meta.get("image_autoencoder_config") or {})
    if not cfg:
        raise ValueError("检查点缺少 image_autoencoder_config")
    if isinstance(cfg.get("image_size"), list):
        cfg["image_size"] = tuple(cfg["image_size"])
    model = ImageAutoencoder(**cfg)
    nn.load_state_dict(model, state, strict=strict)
    return model, meta


class AudioAutoencoder(nn.Module):
    """自研音频自编码器：log-mel 特征 -> 音频 token -> 重建 log-mel，支持端到端训练。"""

    def __init__(self, audio_len: int = 32, in_channels: int = 64, d_model: int = 8,
                 hidden_dim: Optional[int] = None,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.audio_len = int(audio_len)
        if self.audio_len < 4 or self.audio_len % 4 != 0:
            raise ValueError("audio_len 必须为不小于 4 的 4 的倍数")
        self.in_channels = int(in_channels)
        self.d_model = int(d_model)
        self.hidden_dim = int(hidden_dim or max(d_model, in_channels))
        self.grid_size = (1, self.audio_len // 4)
        self.scale = 4
        self.encoder = AudioEncoder(self.in_channels, self.d_model, rng)
        self.decoder = AudioDecoder(self.d_model, out_channels=self.in_channels,
                                    hidden_dim=self.hidden_dim, scale=self.scale, rng=rng)
        self._modules = [self.encoder, self.decoder]

    def config_dict(self) -> dict:
        return {
            "audio_len": self.audio_len,
            "in_channels": self.in_channels,
            "d_model": self.d_model,
            "hidden_dim": self.hidden_dim,
        }

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    def _check_audio(self, audio: np.ndarray) -> np.ndarray:
        x = np.asarray(audio, dtype=np.float64)
        if x.ndim != 3 or x.shape[1] != self.audio_len or x.shape[2] != self.in_channels:
            raise ValueError(
                f"audio 形状应为 (B,{self.audio_len},{self.in_channels})，实际 {x.shape}")
        return x

    def encode(self, audio: np.ndarray) -> np.ndarray:
        return self.encoder.forward(self._check_audio(audio))

    def decode(self, tokens: np.ndarray) -> np.ndarray:
        return self.decoder.forward(tokens)

    def forward(self, audio: np.ndarray) -> np.ndarray:
        x = self._check_audio(audio)
        tokens = self.encoder.forward(x)
        return self.decoder.forward(tokens)

    def backward(self, dout: np.ndarray) -> np.ndarray:
        return self.encoder.backward(self.decoder.backward(dout))

    def reconstruct(self, audio: np.ndarray) -> np.ndarray:
        return self.forward(audio)

    def fit(self, audio: np.ndarray, steps: int = 50, lr: float = 1e-2,
            grad_clip: float = 1.0) -> List[float]:
        """log-mel 重建训练，返回每步 MSE 损失列表。"""
        x = self._check_audio(audio)
        opt = nn.AdamW(self, lr=lr, weight_decay=0.0)
        history: List[float] = []
        self.train(True)
        for _ in range(int(steps)):
            opt.zero_grad()
            pred = self.forward(x)
            loss, dout = nn.mse_loss(pred, x)
            self.backward(dout)
            if grad_clip is not None and grad_clip > 0:
                nn.clip_grad_norm([p for _, p in self.parameters()], grad_clip)
            opt.step()
            history.append(float(loss))
        return history


def save_audio_autoencoder_checkpoint(path: str, model: AudioAutoencoder,
                                      metadata: Optional[dict] = None) -> str:
    meta = {"format": "amika-audio-autoencoder-v1",
            "audio_autoencoder_config": model.config_dict()}
    if metadata:
        meta.update(metadata)
    return nn.save_checkpoint(path, model, metadata=meta)


def load_audio_autoencoder_checkpoint(path: str, strict: bool = True
                                      ) -> Tuple[AudioAutoencoder, Dict]:
    state, meta = nn.load_checkpoint(path, None, strict=False)
    cfg = dict(meta.get("audio_autoencoder_config") or {})
    if not cfg:
        raise ValueError("检查点缺少 audio_autoencoder_config")
    model = AudioAutoencoder(**cfg)
    nn.load_state_dict(model, state, strict=strict)
    return model, meta


def train_audio_decoder(decoder: nn.Module, tokens: np.ndarray, targets: np.ndarray,
                        steps: int = 50, lr: float = 1e-2, grad_clip: float = 1.0,
                        batch_size: Optional[int] = None,
                        rng: Optional[np.random.Generator] = None) -> List[float]:
    """AudioDecoder 监督训练：tokens (B,N,D) -> 目标 log-mel (B,T,n_mels)，返回 MSE 历史。"""
    tok = np.asarray(tokens, dtype=np.float64)
    tgt = np.asarray(targets, dtype=np.float64)
    if tok.ndim != 3 or tgt.ndim != 3 or tok.shape[0] != tgt.shape[0]:
        raise ValueError("tokens 应为 (B,N,D)，targets 应为 (B,T,C) 且批大小一致")
    n = tok.shape[0]
    rng = rng or np.random.default_rng(0)
    opt = nn.AdamW(decoder, lr=lr, weight_decay=0.0)
    history: List[float] = []
    decoder.train(True)
    for _ in range(int(steps)):
        opt.zero_grad()
        if batch_size is not None and 0 < int(batch_size) < n:
            idx = rng.choice(n, size=int(batch_size), replace=False)
            pred = decoder.forward(tok[idx])
            loss, dout = nn.mse_loss(pred, tgt[idx])
        else:
            pred = decoder.forward(tok)
            loss, dout = nn.mse_loss(pred, tgt)
        decoder.backward(dout)
        if grad_clip is not None and grad_clip > 0:
            nn.clip_grad_norm([p for _, p in decoder.parameters()], grad_clip)
        opt.step()
        history.append(float(loss))
    return history


def decode_audio_tokens_to_wav(decoder: AudioDecoder, tokens: np.ndarray, path: str,
                               sr: int = 16000, n_fft: int = 400,
                               hop_length: int = 160, n_iter: int = 8,
                               fmin: float = 0.0, fmax: Optional[float] = None,
                               rng: Optional[np.random.Generator] = None) -> str:
    """把音频 token 解码为 log-mel，再经 Griffin-Lim 重建波形并保存 WAV。"""
    mel = decoder.forward(tokens)[0]
    wave = media.mel_to_waveform(
        mel, sr=sr, n_fft=n_fft, hop_length=hop_length, n_mels=decoder.out_channels,
        fmin=fmin, fmax=fmax, n_iter=n_iter, rng=rng)
    return media.save_wav(path, wave, sr=sr)


class TextToImageModel(nn.Module):
    """自研文本条件图像生成模型：文本 token -> 因果 Transformer -> token 预测 -> ImageDecoder。"""

    def __init__(self, vocab_size: int, image_size: Tuple[int, int] = (8, 8),
                 in_channels: int = 3, d_model: int = 8, num_layers: int = 1,
                 num_heads: int = 2, ffn_dim: int = 16, max_seq: int = 16,
                 hidden_dim: Optional[int] = None,
                 rng: Optional[np.random.Generator] = None) -> None:
        super().__init__()
        rng = rng or np.random.default_rng(0)
        self.vocab_size = int(vocab_size)
        self.image_size = (int(image_size[0]), int(image_size[1]))
        if self.image_size[0] < 4 or self.image_size[1] < 4:
            raise ValueError("image_size 至少为 4x4")
        if self.image_size[0] % 4 != 0 or self.image_size[1] % 4 != 0:
            raise ValueError("image_size 的高宽必须是 4 的倍数")
        self.in_channels = int(in_channels)
        self.d_model = int(d_model)
        self.num_layers = int(num_layers)
        self.num_heads = int(num_heads)
        self.ffn_dim = int(ffn_dim)
        self.max_seq = int(max_seq)
        self.hidden_dim = int(hidden_dim or max(d_model, in_channels))
        self.grid_size = (self.image_size[0] // 4, self.image_size[1] // 4)
        self.n_image_tokens = self.grid_size[0] * self.grid_size[1]
        self.scale = 4

        self.embed = nn.Embedding(self.vocab_size, self.d_model, rng, std=0.02)
        self.pos_emb = nn.Param(rng.normal(0.0, 0.02, size=(self.max_seq, self.d_model)), "pos_emb")
        self.blocks = [nn.TransformerBlock(self.d_model, self.num_heads, self.ffn_dim, rng)
                       for _ in range(self.num_layers)]
        self.ln_f = nn.RMSNorm(self.d_model)
        self.to_tokens = nn.Linear(self.d_model, self.n_image_tokens * self.d_model, rng=rng)
        self.decoder = ImageDecoder(
            d_model=self.d_model, grid_size=self.grid_size, out_channels=self.in_channels,
            hidden_dim=self.hidden_dim, scale=self.scale,
            output_activation="sigmoid", rng=rng,
        )
        self._modules = [self.embed, *self.blocks, self.ln_f, self.to_tokens, self.decoder]
        self._cache = None

    def local_parameters(self):
        return [("pos_emb", self.pos_emb)]

    def config_dict(self) -> dict:
        return {
            "vocab_size": self.vocab_size,
            "image_size": list(self.image_size),
            "in_channels": self.in_channels,
            "d_model": self.d_model,
            "num_layers": self.num_layers,
            "num_heads": self.num_heads,
            "ffn_dim": self.ffn_dim,
            "max_seq": self.max_seq,
            "hidden_dim": self.hidden_dim,
        }

    def num_parameters(self) -> int:
        return int(sum(p.data.size for _, p in self.parameters()))

    def forward(self, text_ids: np.ndarray) -> np.ndarray:
        ids = np.asarray(text_ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        if ids.ndim != 2 or ids.shape[1] < 1 or ids.shape[1] > self.max_seq:
            raise ValueError(f"text_ids 形状应为 (B,T) 且 1<=T<={self.max_seq}，实际 {ids.shape}")
        bsz, seq = ids.shape
        x = self.embed.forward(ids) + self.pos_emb.data[:seq][None, :, :]
        for blk in self.blocks:
            x = blk.forward(x)
        h = self.ln_f.forward(x)
        cond = h[:, -1, :]
        flat = self.to_tokens.forward(cond)
        tokens = flat.reshape(bsz, self.n_image_tokens, self.d_model)
        out = self.decoder.forward(tokens)
        self._cache = (ids, h.shape)
        return out

    def backward(self, dout: np.ndarray) -> np.ndarray:
        ids, h_shape = self._cache
        dtokens = self.decoder.backward(dout)
        dflat = dtokens.reshape(ids.shape[0], self.n_image_tokens * self.d_model)
        dcond = self.to_tokens.backward(dflat)
        dh = np.zeros(h_shape, dtype=np.float64)
        dh[:, -1, :] = dcond
        dx = self.ln_f.backward(dh)
        for blk in reversed(self.blocks):
            dx = blk.backward(dx)
        seq = ids.shape[1]
        self.pos_emb.grad[:seq] += dx.sum(axis=0)
        self.embed.backward(dx)
        return None

    def generate(self, text_ids: np.ndarray, to_uint8: bool = False) -> np.ndarray:
        out = self.forward(text_ids)
        if not to_uint8:
            return out
        return np.clip(out * 255.0 + 0.5, 0, 255).astype(np.uint8)

    def fit(self, text_ids: np.ndarray, images: np.ndarray, steps: int = 50,
            lr: float = 1e-2, grad_clip: float = 1.0) -> List[float]:
        """文本条件图像生成训练：MSE + AdamW + 梯度裁剪，返回每步 loss。"""
        ids = np.asarray(text_ids, dtype=np.int64)
        if ids.ndim == 1:
            ids = ids[None, :]
        x = np.asarray(images, dtype=np.float64)
        if x.ndim != 4 or x.shape[0] != ids.shape[0] or x.shape[3] != self.in_channels:
            raise ValueError("images 形状应为 (B,H,W,C) 且批大小与 text_ids 一致")
        if tuple(x.shape[1:3]) != self.image_size:
            raise ValueError(f"images 尺寸应为 {self.image_size}，实际 {tuple(x.shape[1:3])}")
        if np.max(x) > 1.5:
            x = x / 255.0
        x = np.clip(x, 0.0, 1.0)
        opt = nn.AdamW(self, lr=lr, weight_decay=0.0)
        history: List[float] = []
        self.train(True)
        for _ in range(int(steps)):
            opt.zero_grad()
            pred = self.forward(ids)
            loss, dout = nn.mse_loss(pred, x)
            self.backward(dout)
            if grad_clip is not None and grad_clip > 0:
                nn.clip_grad_norm([p for _, p in self.parameters()], grad_clip)
            opt.step()
            history.append(float(loss))
        return history


def save_text_to_image_checkpoint(path: str, model: TextToImageModel,
                                  metadata: Optional[dict] = None) -> str:
    meta = {"format": "amika-text-to-image-v1",
            "text_to_image_config": model.config_dict()}
    if metadata:
        meta.update(metadata)
    return nn.save_checkpoint(path, model, metadata=meta)


def load_text_to_image_checkpoint(path: str, strict: bool = True
                                  ) -> Tuple[TextToImageModel, Dict]:
    state, meta = nn.load_checkpoint(path, None, strict=False)
    cfg = dict(meta.get("text_to_image_config") or {})
    if not cfg:
        raise ValueError("检查点缺少 text_to_image_config")
    if isinstance(cfg.get("image_size"), list):
        cfg["image_size"] = tuple(cfg["image_size"])
    model = TextToImageModel(**cfg)
    nn.load_state_dict(model, state, strict=strict)
    return model, meta


def train_decoder(decoder: nn.Module, tokens: np.ndarray, targets: np.ndarray,
                  steps: int = 50, lr: float = 1e-2, grad_clip: float = 1.0,
                  batch_size: Optional[int] = None,
                  rng: Optional[np.random.Generator] = None) -> List[float]:
    """通用生成解码器监督训练（ImageDecoder / VideoDecoder），返回 MSE 历史。"""
    tok = np.asarray(tokens, dtype=np.float64)
    tgt = np.asarray(targets, dtype=np.float64)
    if np.max(tgt) > 1.5:
        tgt = tgt / 255.0
    tgt = np.clip(tgt, 0.0, 1.0)
    n = tok.shape[0]
    if tgt.shape[0] != n:
        raise ValueError(f"tokens 与 targets 批大小不一致: {tok.shape[0]} vs {tgt.shape[0]}")
    rng = rng or np.random.default_rng(0)
    opt = nn.AdamW(decoder, lr=lr, weight_decay=0.0)
    history: List[float] = []
    decoder.train(True)
    for _ in range(int(steps)):
        opt.zero_grad()
        if batch_size is not None and 0 < int(batch_size) < n:
            idx = rng.choice(n, size=int(batch_size), replace=False)
            pred = decoder.forward(tok[idx])
            loss, dout = nn.mse_loss(pred, tgt[idx])
        else:
            pred = decoder.forward(tok)
            loss, dout = nn.mse_loss(pred, tgt)
        decoder.backward(dout)
        if grad_clip is not None and grad_clip > 0:
            nn.clip_grad_norm([p for _, p in decoder.parameters()], grad_clip)
        opt.step()
        history.append(float(loss))
    return history


def decode_tokens_to_png(decoder: ImageDecoder, tokens: np.ndarray, path: str) -> str:
    """把视觉 token 解码为图像并保存 PNG，返回输出路径。"""
    img = decoder.decode_image(tokens)
    frame = img[0]
    if frame.shape[2] == 1:
        frame = frame[:, :, 0]
    return media.save_png(path, frame)


def decode_video_tokens_to_gif(decoder: VideoDecoder, tokens: np.ndarray, path: str,
                               fps: float = 4.0, loop: int = 0) -> str:
    """把视频 token 解码为多帧并保存动画 GIF，返回输出路径。"""
    frames = decoder.decode_video(tokens)
    return media.save_gif(path, frames[0], fps=fps, loop=loop)


__all__ = [
    "ImageEncoder", "ImageAutoencoder",
    "save_image_autoencoder_checkpoint", "load_image_autoencoder_checkpoint",
    "AudioAutoencoder", "save_audio_autoencoder_checkpoint",
    "load_audio_autoencoder_checkpoint", "train_audio_decoder",
    "decode_audio_tokens_to_wav",
    "TextToImageModel", "save_text_to_image_checkpoint", "load_text_to_image_checkpoint",
    "train_decoder", "decode_tokens_to_png", "decode_video_tokens_to_gif",
]