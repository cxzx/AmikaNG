"""原始图像/音频 -> 自研多模态主核心张量的桥接层（纯 NumPy）。

补齐“文件解码 -> 统一多模态模型”的最后一公里：
  * ``prepare_image``：支持 PNG/BMP/PNM/GIF/JPEG 文件路径或数组，双线性缩放、
    归一化，输出模型所需的 ``(1,H,W,C)``；
  * ``prepare_audio``：支持 WAV 文件路径、波形数组或预计算 log-mel，重采样、
    log-mel 特征、按目标帧数裁剪/补零，输出 ``(1,T,n_mels)``；
  * ``MultimodalRawPipeline``：把图像/音频文件直接送入 ``MultimodalTransformerLM``
    做条件文本生成。

注意：只使用本工程 ``media`` 自带解码器，不依赖 PIL/librosa/ffmpeg。
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional, Tuple, Union

import numpy as np

from . import media


def resize_image_bilinear(image: np.ndarray, size: Tuple[int, int]) -> np.ndarray:
    """把 ``(H,W,C)`` 或 ``(H,W)`` 图像双线性缩放到 ``size=(out_h,out_w)``。"""
    arr = np.asarray(image, dtype=np.float64)
    was_2d = arr.ndim == 2
    if was_2d:
        arr = arr[:, :, None]
    if arr.ndim != 3:
        raise ValueError(f"图像应为 (H,W,C) 或 (H,W)，收到 {arr.shape}")
    if len(size) != 2 or int(size[0]) <= 0 or int(size[1]) <= 0:
        raise ValueError("size 必须是两个正整数 (out_h, out_w)")
    out_h, out_w = int(size[0]), int(size[1])
    h, w, c = arr.shape
    if (h, w) == (out_h, out_w):
        return arr[:, :, 0].copy() if was_2d else arr.copy()
    ys = np.linspace(0.0, h - 1, out_h) if out_h > 1 else np.zeros(1)
    xs = np.linspace(0.0, w - 1, out_w) if out_w > 1 else np.zeros(1)
    y0 = np.floor(ys).astype(np.int64)
    x0 = np.floor(xs).astype(np.int64)
    y1 = np.minimum(y0 + 1, h - 1)
    x1 = np.minimum(x0 + 1, w - 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]
    top = arr[y0][:, x0] * (1.0 - wx) + arr[y0][:, x1] * wx
    bot = arr[y1][:, x0] * (1.0 - wx) + arr[y1][:, x1] * wx
    out = top * (1.0 - wy) + bot * wy
    return out[:, :, 0] if was_2d else out


def prepare_image(source: Union[str, Path, np.ndarray], size: Tuple[int, int] = (32, 32),
                  channels: Optional[int] = None, normalize: bool = True) -> np.ndarray:
    """读取图像文件或数组 -> ``(1,out_h,out_w,C)`` float64 特征图。"""
    if isinstance(source, (str, Path)):
        ch = 3 if channels is None else int(channels)
        arr = media.load_image(str(source), size=(int(size[0]), int(size[1])),
                               channels=ch, normalize=normalize)
    else:
        arr = np.asarray(source, dtype=np.float64)
        if arr.ndim == 2:
            arr = arr[:, :, None]
        if arr.ndim != 3:
            raise ValueError(f"图像数组应为 (H,W,C) 或 (H,W)，收到 {arr.shape}")
        arr = resize_image_bilinear(arr, size)
        if channels is not None and arr.shape[2] != int(channels):
            raise ValueError(f"图像通道数 {arr.shape[2]} 与要求 channels={channels} 不一致")
        if normalize:
            if float(np.max(arr)) > 1.5:
                arr = arr / 255.0
            arr = np.clip(arr, 0.0, 1.0)
    return arr[None, :, :, :]


def prepare_audio(source: Union[str, Path, np.ndarray], sample_rate: int = 16000,
                  target_sr: int = 16000, n_mels: int = 64,
                  target_frames: Optional[int] = None,
                  max_frames: Optional[int] = None,
                  n_fft: int = 400, hop_length: int = 160,
                  is_spectrogram: Optional[bool] = None) -> np.ndarray:
    """读取 WAV / 波形 / log-mel -> ``(1,T,n_mels)`` float64，可直接送入 AudioEncoder。"""
    if int(n_mels) < 1:
        raise ValueError("n_mels 必须为正整数")
    if target_frames is not None and int(target_frames) < 1:
        raise ValueError("target_frames 必须为正整数")
    if max_frames is not None and int(max_frames) < 1:
        raise ValueError("max_frames 必须为正整数")
    if isinstance(source, (str, Path)):
        feats, _ = media.load_audio(str(source), target_sr=int(target_sr),
                                    n_mels=int(n_mels), n_fft=int(n_fft),
                                    hop_length=int(hop_length))
    else:
        arr = np.asarray(source, dtype=np.float64)
        spec = bool(is_spectrogram) if is_spectrogram is not None else (
            arr.ndim == 2 and arr.shape[1] == int(n_mels))
        if spec:
            if arr.ndim != 2 or arr.shape[1] != int(n_mels):
                raise ValueError(f"频谱应为 (T,{n_mels})，收到 {arr.shape}")
            feats = arr
        else:
            wave = arr.reshape(-1)
            if int(sample_rate) != int(target_sr):
                wave = media.resample_audio(wave, int(sample_rate), int(target_sr))
            feats = media.log_mel_spectrogram(wave, sr=int(target_sr),
                                              n_mels=int(n_mels), n_fft=int(n_fft),
                                              hop_length=int(hop_length))
    if max_frames is not None and feats.shape[0] > int(max_frames):
        feats = feats[:int(max_frames)]
    if target_frames is not None:
        tf = int(target_frames)
        if feats.shape[0] < tf:
            pad = np.zeros((tf - feats.shape[0], feats.shape[1]), dtype=np.float64)
            feats = np.concatenate([feats, pad], axis=0)
        elif feats.shape[0] > tf:
            feats = feats[:tf]
    return feats[None, :, :]


class MultimodalRawPipeline:
    """把原始图像/音频输入直接桥接进 ``MultimodalTransformerLM`` 做条件生成。"""

    def __init__(self, model, image_size: Tuple[int, int] = (16, 16),
                 audio_n_mels: int = 16, audio_target_frames: Optional[int] = None,
                 audio_max_frames: Optional[int] = None,
                 sample_rate: int = 16000) -> None:
        self.model = model
        self.image_size = (int(image_size[0]), int(image_size[1]))
        self.audio_n_mels = int(audio_n_mels)
        self.audio_target_frames = None if audio_target_frames is None else int(audio_target_frames)
        self.audio_max_frames = None if audio_max_frames is None else int(audio_max_frames)
        self.sample_rate = int(sample_rate)
        if self.audio_n_mels != int(model.audio_channels):
            raise ValueError(
                f"audio_n_mels={self.audio_n_mels} 必须等于模型 audio_channels={model.audio_channels}")

    def image_tensor(self, source: Union[str, Path, np.ndarray]) -> np.ndarray:
        return prepare_image(source, size=self.image_size,
                             channels=int(self.model.image_channels))

    def audio_tensor(self, source: Union[str, Path, np.ndarray]) -> np.ndarray:
        return prepare_audio(
            source, sample_rate=self.sample_rate, target_sr=self.sample_rate,
            n_mels=self.audio_n_mels, target_frames=self.audio_target_frames,
            max_frames=self.audio_max_frames)

    def generate(self, prompt_ids: np.ndarray, image: Optional[object] = None,
                 audio: Optional[object] = None, max_new_tokens: int = 16,
                 temperature: float = 1.0, top_k: Optional[int] = None,
                 rng: Optional[np.random.Generator] = None) -> np.ndarray:
        img = None if image is None else self.image_tensor(image)
        aud = None if audio is None else self.audio_tensor(audio)
        return self.model.generate_text(
            prompt_ids, image=img, audio=aud, max_new_tokens=max_new_tokens,
            temperature=temperature, top_k=top_k, rng=rng)

    def describe(self) -> dict:
        return {
            "image_size": self.image_size,
            "image_channels": int(self.model.image_channels),
            "audio_n_mels": self.audio_n_mels,
            "audio_target_frames": self.audio_target_frames,
            "audio_max_frames": self.audio_max_frames,
            "sample_rate": self.sample_rate,
        }


__all__ = [
    "resize_image_bilinear", "prepare_image", "prepare_audio",
    "MultimodalRawPipeline",
]