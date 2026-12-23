"""多模态桥接适配器：把原始图像/音频与 ``MultimodalTransformerLM`` 统一编排。

补齐架构 Proposed 项中的 ``multimodal_bridge``：
  * 图像/音频预处理 → 模型编码 → 隐藏特征 / 条件生成；
  * 支持从 ``amika-multimodal-npz-v1`` 检查点恢复；
  * 供 ``SuperMultimodal`` 按配置懒加载，不改变纯文本主链路默认行为。
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Optional

import numpy as np

from .multimodal_core import MultimodalTransformerLM, load_multimodal_checkpoint, save_multimodal_checkpoint
from .multimodal_io import MultimodalRawPipeline
from .multimodal_training import evaluate_multimodal, generate_multimodal, train_multimodal

DEFAULT_MINIMAL_CONFIG = {
    "vocab_size": 32, "d_model": 16, "num_layers": 1, "num_heads": 2,
    "ffn_dim": 32, "max_seq": 48, "max_image_tokens": 8, "max_audio_tokens": 8,
    "image_channels": 3, "audio_channels": 1, "dropout": 0.0,
    "tie_weights": True,
}


class MultimodalBridge:
    """原始多模态输入 ↔ 自研多模态语言模型桥接器。"""

    def __init__(self, model: MultimodalTransformerLM, *, meta: Optional[dict] = None,
                 image_size: tuple[int, int] = (32, 32), audio_n_mels: Optional[int] = None,
                 audio_target_frames: Optional[int] = None, audio_max_frames: Optional[int] = None,
                 sample_rate: int = 16000, checkpoint_path: Optional[str | Path] = None):
        self.model = model
        self.meta = dict(meta or {})
        self.checkpoint_path = str(checkpoint_path) if checkpoint_path else None
        n_mels = int(audio_n_mels if audio_n_mels is not None else model.audio_channels)
        self.pipeline = MultimodalRawPipeline(
            model, image_size=image_size, audio_n_mels=n_mels,
            audio_target_frames=audio_target_frames, audio_max_frames=audio_max_frames,
            sample_rate=int(sample_rate),
        )
        self.loaded_at = time.time()

    @classmethod
    def from_config(cls, config: Optional[dict] = None, *, seed: int = 0,
                    image_size: tuple[int, int] = (32, 32), **kwargs) -> "MultimodalBridge":
        cfg = dict(DEFAULT_MINIMAL_CONFIG)
        cfg.update(config or {})
        model = MultimodalTransformerLM(**cfg, rng=np.random.default_rng(int(seed)))
        return cls(model, meta={"config": cfg}, image_size=image_size, **kwargs)

    @classmethod
    def from_checkpoint(cls, path: str | Path, *, image_size: tuple[int, int] = (32, 32),
                        audio_target_frames: Optional[int] = None,
                        audio_max_frames: Optional[int] = None,
                        sample_rate: int = 16000) -> "MultimodalBridge":
        model, meta = load_multimodal_checkpoint(str(path))
        return cls(model, meta=meta, image_size=image_size,
                   audio_target_frames=audio_target_frames, audio_max_frames=audio_max_frames,
                   sample_rate=sample_rate, checkpoint_path=path)

    # ------------------------------------------------------------------ 特征与生成
    def image_tensor(self, source) -> np.ndarray:
        return self.pipeline.image_tensor(source)

    def audio_tensor(self, source) -> np.ndarray:
        return self.pipeline.audio_tensor(source)

    def encode(self, *, text_ids=None, image=None, audio=None) -> dict:
        """编码文本/图像/音频并返回隐藏状态与各模态切片。"""
        img_t = None if image is None else (image if isinstance(image, np.ndarray) and image.ndim == 4
                                            else self.pipeline.image_tensor(image))
        aud_t = None if audio is None else (audio if isinstance(audio, np.ndarray) and audio.ndim == 3
                                            else self.pipeline.audio_tensor(audio))
        if text_ids is not None:
            text_ids = np.asarray(text_ids, dtype=np.int64)
            if text_ids.ndim == 1:
                text_ids = text_ids[None, :]
        hidden = self.model.encode(text_ids=text_ids, image=img_t, audio=aud_t)
        layout = dict(self.model._layout or {})
        return {"hidden": hidden, "layout": layout,
                "pooled": hidden.mean(axis=1) if hidden.ndim == 3 else hidden}

    def encode_image(self, source) -> dict:
        return self.encode(image=source)

    def encode_audio(self, source) -> dict:
        return self.encode(audio=source)

    def generate(self, prompt_ids, *, image=None, audio=None, max_new_tokens: int = 16,
                 temperature: float = 0.0, top_k: Optional[int] = None,
                 seed: Optional[int] = None) -> np.ndarray:
        prompt_ids = np.asarray(prompt_ids, dtype=np.int64)
        if prompt_ids.ndim == 1:
            prompt_ids = prompt_ids[None, :]
        return generate_multimodal(self.model, prompt_ids, image=image, audio=audio,
                                   max_new_tokens=max_new_tokens, temperature=temperature,
                                   top_k=top_k, rng=np.random.default_rng(seed) if seed is not None else None)

    def train(self, batches, *, steps: Optional[int] = None, lr: float = 1e-3,
              weight_decay: float = 0.01, grad_clip: float = 1.0) -> dict:
        return train_multimodal(self.model, batches, steps=steps, lr=lr,
                                weight_decay=weight_decay, grad_clip=grad_clip)

    def evaluate(self, batches) -> dict:
        return evaluate_multimodal(self.model, batches)

    def save(self, path: str | Path, *, metadata: Optional[dict] = None) -> str:
        meta = {"bridge": "amika-multimodal-bridge-v1", **(self.meta or {})}
        if metadata:
            meta.update(metadata)
        self.checkpoint_path = save_multimodal_checkpoint(str(path), self.model, meta)
        return self.checkpoint_path

    def describe(self) -> dict:
        return {"bridge": "amika-multimodal-bridge-v1",
                "checkpoint_path": self.checkpoint_path,
                "model": self.model.config_dict(),
                "parameters": self.model.num_parameters(),
                "pipeline": self.pipeline.describe(),
                "layout": dict(self.model._layout or {}),
                "meta": dict(self.meta or {})}

    def status(self) -> dict:
        return {"available": True, "loaded": True, "checkpoint": self.checkpoint_path,
                "parameters": self.model.num_parameters(),
                "modalities": ["text", "image", "audio"],
                "image_size": list(self.pipeline.image_size),
                "audio_n_mels": self.pipeline.audio_n_mels,
                "d_model": int(self.model.d_model),
                "max_seq": int(self.model.max_seq)}


def load_bridge_from_config(config: Optional[dict] = None) -> Optional[MultimodalBridge]:
    """从配置读取 ``multimodal_bridge.checkpoint`` 或 ``bridge_checkpoint``；未配置返回 None。"""
    cfg = config if isinstance(config, dict) else {}
    mb = cfg.get("multimodal_bridge") if isinstance(cfg.get("multimodal_bridge"), dict) else {}
    path = (mb.get("checkpoint") or mb.get("path") or cfg.get("multimodal_bridge_checkpoint")
            or cfg.get("bridge_checkpoint"))
    if not path:
        return None
    p = Path(str(path)).expanduser()
    if not p.is_file():
        return None
    size = mb.get("image_size") or [32, 32]
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        size = (32, 32)
    return MultimodalBridge.from_checkpoint(
        p, image_size=(int(size[0]), int(size[1])),
        audio_target_frames=mb.get("audio_target_frames"),
        audio_max_frames=mb.get("audio_max_frames"),
        sample_rate=int(mb.get("sample_rate") or 16000),
    )


__all__ = ["MultimodalBridge", "load_bridge_from_config", "DEFAULT_MINIMAL_CONFIG"]
