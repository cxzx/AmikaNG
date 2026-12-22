"""兼容薄入口：TTS 适配与播放实现已并入 NumPy 主核 ``amika_ng.selfmodel.sound``。"""
from __future__ import annotations

from ..selfmodel.sound import (
    PIPER_RELEASE_URL, VOICE_BASE_URL, VOICE_ASSETS, ALIASES,
    TtsError, TtsUnavailable, normalize_lang, clean_text, wav_levels,
    stop_playback, play_wav, download_file, install_piper, install_voice,
    install_assets, PiperTts,
)

__all__ = [
    "PIPER_RELEASE_URL", "VOICE_BASE_URL", "VOICE_ASSETS", "ALIASES",
    "TtsError", "TtsUnavailable", "normalize_lang", "clean_text", "wav_levels",
    "stop_playback", "play_wav", "download_file", "install_piper", "install_voice",
    "install_assets", "PiperTts",
]