"""生成式媒体原型测试：验证能真实产出可播放 MP4，并诚实标记 grade。"""
from __future__ import annotations

import subprocess
from pathlib import Path

import cv2

from amika_ng import generative_media as gm


def test_video_generation_writes_playable_mp4(tmp_path):
    out = tmp_path / "v.mp4"
    r = gm.generate_video("海边日落 青龙", out, duration=0.8, fps=8, size=(160, 120))
    assert r["ok"] and r["capability"] == "video_generation"
    assert r["grade"] == "procedural_prototype"
    assert out.is_file() and out.stat().st_size > 0
    cap = cv2.VideoCapture(str(out))
    try:
        assert cap.isOpened()
        ok, frame = cap.read()
        assert ok and frame is not None and frame.shape[:2] == (120, 160)
    finally:
        cap.release()


def test_digital_human_generation_writes_video_and_audio(tmp_path):
    out = tmp_path / "a.mp4"
    r = gm.generate_digital_human("你好，我是东方青龙。", out, fps=8, size=(160, 213))
    assert r["ok"] and r["capability"] == "digital_human_generation"
    assert r["grade"] == "2.5d_prototype" and r["audio_track"] is True
    assert out.is_file() and out.stat().st_size > 0
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(out)],
        capture_output=True, text=True, timeout=30,
    )
    kinds = {line.strip() for line in probe.stdout.splitlines() if line.strip()}
    assert "video" in kinds and "audio" in kinds


def test_video_and_digital_human_are_multimodal_output_modalities():
    from amika_ng.selfmodel import multimodal_modalities as mm
    s = mm.status()
    assert "video" in s["input_modalities"]
    assert {"text", "image", "audio", "video", "digital_human"} <= set(s["output_modalities"])
    assert mm.modality_for_capability("video_generation")["id"] == "video"
    dh = mm.modality_for_capability("digital_human_generation")
    assert dh and dh["id"] == "digital_human" and dh["direction"] == "output"
    st = gm.status()
    assert st["video_generation"]["modality"] == "video"
    assert st["digital_human_generation"]["modality"] == "digital_human"
