# -*- coding: utf-8 -*-
"""龙女思维轨迹声纹生成器（原型 / T438）。

将模型推理过程的结构化元数据（阶段数、耗时、分支数、置信度区间）
确定性映射为单声道 16bit PCM WAV 抽象声纹：

- 阶段数量  -> 节奏分段（哈希决定每段基频与间隔）
- 阶段耗时  -> 每段持续时间
- 分支数量  -> 音符密度（每段内音符个数）
- 置信度    -> 音色参数（谐波混合系数与包络衰减）

不读取、不播放任何模型内部原始思维文本；固定采样率保证结果可复现。
仅新增本脚本，不修改五态表达状态机 / 情绪调节 / ASR / TTS / 对话面板。
"""
from __future__ import annotations

import hashlib
import math
import struct
import sys
import wave
from pathlib import Path

SAMPLE_RATE = 16000  # 固定采样率，保证可复现
BITS_PER_SAMPLE = 16
CHANNELS = 1


def _validate_metadata(metadata):
    """校验结构化元数据，非法参数抛 ValueError。"""
    if not isinstance(metadata, dict):
        raise ValueError("metadata 必须是 dict")
    stages = metadata.get("stages")
    durations = metadata.get("stage_durations")
    branches = metadata.get("stage_branches")
    confidence = metadata.get("confidence_range")

    if not isinstance(stages, int) or isinstance(stages, bool) or stages < 1 or stages > 64:
        raise ValueError("stages 必须是 1..64 的整数")
    if not isinstance(durations, (list, tuple)) or len(durations) != stages:
        raise ValueError("stage_durations 长度必须等于 stages")
    for d in durations:
        if not isinstance(d, (int, float)) or not (0.05 <= float(d) <= 30.0):
            raise ValueError("每段耗时必须在 0.05..30.0 秒")
    if not isinstance(branches, (list, tuple)) or len(branches) != stages:
        raise ValueError("stage_branches 长度必须等于 stages")
    for b in branches:
        if not isinstance(b, int) or isinstance(b, bool) or b < 1 or b > 32:
            raise ValueError("每段分支数必须是 1..32 的整数")
    if (not isinstance(confidence, (list, tuple)) or len(confidence) != 2
            or not (0.0 <= float(confidence[0]) <= float(confidence[1]) <= 1.0)):
        raise ValueError("confidence_range 必须是 [低,高]，0.0<=低<=高<=1.0")
    return stages, [float(x) for x in durations], list(branches), (
        float(confidence[0]), float(confidence[1]))


def _seed(*parts) -> int:
    h = hashlib.sha256("|".join(str(p) for p in parts).encode("utf-8"))
    return int(h.hexdigest()[:8], 16)


def _tone(freq, dur, harmonic_mix, decay, amp):
    """生成一段单音 PCM 采样（int16 列表）。"""
    n = max(1, int(dur * SAMPLE_RATE))
    out = []
    for i in range(n):
        t = i / SAMPLE_RATE
        env = math.exp(-decay * t) * (1.0 - math.exp(-80.0 * t))
        s = (math.sin(2 * math.pi * freq * t)
             + harmonic_mix * math.sin(4 * math.pi * freq * t)
             + (harmonic_mix * 0.5) * math.sin(6 * math.pi * freq * t))
        v = int(max(-1.0, min(1.0, amp * env * s / (1.0 + 1.5 * harmonic_mix))) * 32767)
        out.append(v)
    return out


def _silence(dur):
    return [0] * max(0, int(dur * SAMPLE_RATE))


def generate_signature(metadata, output_path):
    """公开入口：由推理结构元数据生成 WAV 声纹。

    返回 dict：sha256 摘要、路径、采样率、时长、是否有效。
    非法参数抛 ValueError。
    """
    stages, durations, branches, (c_lo, c_hi) = _validate_metadata(metadata)
    p = Path(output_path)
    if not p.parent.exists():
        p.parent.mkdir(parents=True, exist_ok=True)

    # 置信度区间 -> 音色：区间窄且高 -> 谐波干净、包络长；区间宽/低 -> 谐波杂、包络快
    conf_mid = (c_lo + c_hi) / 2.0
    conf_width = c_hi - c_lo
    harmonic_mix = 0.9 * (1.0 - conf_mid) + 0.4 * conf_width
    decay = 1.2 + 6.0 * conf_width + 2.0 * (1.0 - conf_mid)
    base_amp = 0.25 + 0.35 * conf_mid

    pcm = []
    total_dur = 0.0
    for idx in range(stages):
        seed = _seed("T438", idx, stages, branches[idx], durations[idx], c_lo, c_hi)
        freq = 180.0 + (seed % 55) * 9.0            # 哈希决定基频
        note_count = max(1, min(16, branches[idx]))  # 分支数 -> 音符密度
        seg_dur = durations[idx]                     # 耗时 -> 持续时间
        note_dur = seg_dur / (2 * note_count)        # 音符间留停顿
        gap = note_dur
        for k in range(note_count):
            f = freq * (1.0 + 0.06 * ((seed >> (k % 16)) & 3))
            pcm.extend(_tone(f, note_dur, harmonic_mix, decay, base_amp))
            pcm.extend(_silence(gap * 0.25))
        total_dur += seg_dur
        if idx < stages - 1:
            pause = 0.02 + ((seed >> 8) % 5) * 0.01  # 阶段间停顿
            pcm.extend(_silence(pause))
            total_dur += pause

    frames = struct.pack("<%dh" % len(pcm), *pcm)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(CHANNELS)
        w.setsampwidth(BITS_PER_SAMPLE // 8)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(frames)

    digest = hashlib.sha256(frames).hexdigest()
    with wave.open(str(p), "rb") as w:
        valid = (w.getnchannels() == CHANNELS
                 and w.getsampwidth() == BITS_PER_SAMPLE // 8
                 and w.getframerate() == SAMPLE_RATE
                 and w.getnframes() > 0)
    duration = len(pcm) / SAMPLE_RATE
    return {
        "path": str(p),
        "sha256": digest,
        "sample_rate": SAMPLE_RATE,
        "duration_s": round(duration, 3),
        "valid": bool(valid),
    }


def _main() -> int:
    out_dir = Path(__file__).resolve().parent.parent / "output" / "thought_signature"
    md_a = {
        "stages": 3,
        "stage_durations": [0.8, 1.2, 0.6],
        "stage_branches": [2, 5, 3],
        "confidence_range": [0.55, 0.90],
    }
    md_b = {
        "stages": 5,
        "stage_durations": [0.5, 0.9, 1.4, 0.7, 1.0],
        "stage_branches": [1, 2, 8, 4, 2],
        "confidence_range": [0.20, 0.45],
    }
    r_a = generate_signature(md_a, out_dir / "signature_a.wav")
    r_b = generate_signature(md_b, out_dir / "signature_b.wav")

    print("SIGNATURE_GENERATED")
    for r in (r_a, r_b):
        print("file=%s sample_rate=%d duration_s=%.3f sha256=%s" % (
            r["path"], r["sample_rate"], r["duration_s"], r["sha256"]))
    if r_a["sha256"] != r_b["sha256"]:
        print("SIGNATURE_DISTINCT sha256_a=%s sha256_b=%s" % (r_a["sha256"], r_b["sha256"]))
    else:
        print("FAIL distinct check")
        return 1
    if r_a["valid"] and r_b["valid"]:
        print("AUDIO_VALID")
        print("PASS")
        return 0
    print("FAIL validity check")
    return 1


if __name__ == "__main__":
    sys.exit(_main())
