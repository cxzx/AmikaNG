"""Amika 自研真实语料采集（阶段 5 配套）：系统内录 + 本地 Whisper 转写 + 自动切片成训练语料。

用途：
    - record：从 Windows 默认扬声器 loopback 内录一段正在播放的真实人声（需用户确认有权使用）；
    - transcribe：调用项目自带 whisper.cpp + 本地模型转写并输出带时间戳片段；
    - build：按时间戳把录音切成 16k 单声道 wav + 同名 txt，写入 manifest.jsonl，可直接喂给
      `python -m amika_ng.cli selfmodel speech3-auto --corpus <目录>`。
    - eval：对任意参考 WAV 或生成 WAV 做客观指标与代理分评测。

CLI：
    python -m amika_ng.selfmodel.speech_capture record --seconds 60 --out data\\real_ref.wav
    python -m amika_ng.selfmodel.speech_capture build --wav data\\real_ref.wav --corpus data\\speech_real_tv --lang zh --voice longnv
    python -m amika_ng.selfmodel.speech_capture all --seconds 60 --corpus data\\speech_real_tv --lang zh --voice longnv
    python -m amika_ng.selfmodel.speech_capture eval --wav data\\real_ref.wav
"""
from __future__ import annotations

import argparse
import json
import os
import re
import time
import wave
from pathlib import Path
from typing import Optional

from . import speech_eval as se

np = se.np
SR = 16000


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _write_pcm16_wav(path: str | Path, pcm16: bytes, sr: int = SR) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(p), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(int(sr))
        w.writeframes(pcm16)
    return p


def _read_wav_pcm16(path: str | Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as w:
        ch = w.getnchannels()
        sr = w.getframerate()
        sw = w.getsampwidth()
        raw = w.readframes(w.getnframes())
    if sw != 2:
        raise ValueError(f"仅支持 16-bit PCM WAV，当前 sampwidth={sw}")
    x = np.frombuffer(raw, dtype=np.int16).astype(np.float64) / 32768.0
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    return x, sr


def _write_samples_wav(path: str | Path, samples: np.ndarray, sr: int = SR) -> Path:
    x = np.asarray(samples, dtype=np.float64)
    peak = float(np.max(np.abs(x))) if x.size else 0.0
    if peak > 0.98:
        x = x * (0.98 / peak)
    pcm = np.clip(np.round(x * 32767.0), -32768, 32767).astype(np.int16).tobytes()
    return _write_pcm16_wav(path, pcm, sr)


def _find_asr_runtime(model: Optional[str | Path] = None, binary: Optional[str | Path] = None) -> tuple[Path, Path]:
    root = _repo_root()
    bin_path = Path(binary) if binary else root / "runtime" / "asr" / "whisper-cli.exe"
    if model:
        mod_path = Path(model)
    else:
        cands = [
            root / "runtime" / "asr" / "models" / "ggml-large-v3-turbo-q5_0.bin",
            root / "runtime" / "asr" / "models" / "ggml-base-q5_1.bin",
        ]
        mod_path = next((p for p in cands if p.is_file()), cands[0])
    return bin_path, mod_path


def record_loopback(seconds: float = 60.0, out_wav: str | Path = "data/real_ref.wav",
                    *, device: Optional[str] = None, block_ms: int = 100) -> dict:
    """内录系统正在播放的声音（默认扬声器 loopback），输出 16k 单声道 WAV。"""
    import threading
    from .ears import (device_summary, select_device, capture_blocks,
                     ensure_com_initialized)
    ensure_com_initialized()
    devices = device_summary().get("loopbacks") or []
    if not devices:
        raise RuntimeError("没有找到系统内录 loopback 设备")
    dev = select_device(devices, device or "auto", "loopback") or devices[0]
    stop = threading.Event()
    chunks: list[bytes] = []
    started = time.time()
    for pcm in capture_blocks(dev, stop, block_ms=block_ms, native_rate=SR):
        chunks.append(pcm)
        if time.time() - started >= float(seconds):
            stop.set()
            break
    pcm_all = b"".join(chunks)
    if not pcm_all:
        raise RuntimeError("没有采集到系统音频（可能当前没有播放声音）")
    out = _write_pcm16_wav(out_wav, pcm_all, SR)
    x = np.frombuffer(pcm_all, dtype=np.int16).astype(np.float64) / 32768.0
    m = se.evaluate_audio(x, SR)
    return {"ok": True, "wav": str(out), "seconds": round(len(x) / SR, 2), "bytes": out.stat().st_size,
            "device": dev.name, "metrics": m}


def transcribe_wav(wav_path: str | Path, *, lang: str = "zh", model: Optional[str | Path] = None,
                   binary: Optional[str | Path] = None, threads: int = 0) -> dict:
    from ..interpret.asr import WhisperCppAsr
    bin_path, mod_path = _find_asr_runtime(model=model, binary=binary)
    threads = int(threads or os.environ.get("AMIKA_WHISPER_THREADS") or 4)
    asr = WhisperCppAsr(bin_path, mod_path, threads=threads, language=lang or "auto")
    wav_abs = Path(wav_path).resolve()
    detected, segs = asr.transcribe(wav_abs, language=lang or "auto")
    items = [{"start": round(float(s.t_start), 3), "end": round(float(s.t_end), 3), "text": s.text}
             for s in segs if (s.text or "").strip()]
    return {"ok": True, "wav": str(wav_path), "detected_language": detected, "segments": items,
            "model": str(mod_path), "binary": str(bin_path)}


def _split_text_chunks(text: str, max_chars: int = 24) -> list[str]:
    text = re.sub(r"\s+", " ", text.strip())
    if len(text) <= max_chars:
        return [text] if text else []
    parts = [p for p in re.split(r"(?<=[。！？；!?;])", text) if p.strip()]
    out: list[str] = []
    for p in parts:
        p = p.strip()
        if len(p) <= max_chars:
            if p:
                out.append(p)
            continue
        cur = ""
        for piece in re.split(r"(?<=[，,、])", p):
            if not piece:
                continue
            if len(cur) + len(piece) <= max_chars:
                cur += piece
            else:
                if cur.strip():
                    out.append(cur.strip())
                cur = piece
        if cur.strip():
            out.append(cur.strip())
    # 再兜底按字符切
    final: list[str] = []
    for chunk in out:
        while len(chunk) > max_chars:
            final.append(chunk[:max_chars])
            chunk = chunk[max_chars:]
        if chunk.strip():
            final.append(chunk.strip())
    return final


def build_corpus_from_recording(wav_path: str | Path, corpus_dir: str | Path, *,
                                lang: str = "zh", voice: str = "longnv", speaker: str = "real_ref",
                                model: Optional[str | Path] = None, binary: Optional[str | Path] = None,
                                min_s: float = 0.9, max_s: float = 12.0, pad_s: float = 0.10,
                                max_chars: Optional[int] = None, prefix: str = "real",
                                source_note: str = "user-authorized real recording") -> dict:
    """转写录音并按句切片，生成 manifest.jsonl + wav + 同名 txt，供 speech3 训练。"""
    if max_chars is None:
        max_chars = 24 if (lang or "").lower().startswith("zh") else 90
    trans = transcribe_wav(wav_path, lang=lang, model=model, binary=binary)
    x, sr = _read_wav_pcm16(wav_path)
    if sr != SR:
        raise ValueError(f"需要 16k WAV，当前 {sr}Hz；请先重采样")
    dur = len(x) / float(sr)
    out_dir = Path(corpus_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest: list[dict] = []
    made = 0
    skipped = 0
    for seg in trans["segments"]:
        t0 = max(0.0, float(seg["start"]) - pad_s)
        t1 = min(dur, float(seg["end"]) + pad_s)
        text = (seg["text"] or "").strip()
        if not text or t1 - t0 < min_s:
            skipped += 1
            continue
        chunks = _split_text_chunks(text, max_chars=max_chars)
        if not chunks:
            skipped += 1
            continue
        total_chars = sum(max(1, len(c)) for c in chunks)
        cur = t0
        span = t1 - t0
        for ci, chunk in enumerate(chunks):
            if ci == len(chunks) - 1:
                a, b = cur, t1
            else:
                share = max(1, len(chunk)) / total_chars
                b = min(t1, cur + span * share)
                a, cur = cur, b
            # 轨道内按采样裁剪
            s0 = max(0, int(round(a * sr)))
            s1 = min(len(x), int(round(b * sr)))
            if s1 - s0 < int(min_s * sr):
                skipped += 1
                continue
            clip = x[s0:s1]
            # 简单去直流 + 峰值归一化到 0.85
            clip = clip - float(np.mean(clip))
            pk = float(np.max(np.abs(clip))) if clip.size else 0.0
            if pk > 1e-5:
                clip = clip * (0.85 / pk)
            name = f"{prefix}_{made:04d}.wav"
            _write_samples_wav(out_dir / name, clip)
            (out_dir / f"{prefix}_{made:04d}.txt").write_text(chunk, encoding="utf-8")
            manifest.append({
                "audio": name, "text": chunk, "lang": "zh-CN" if lang.startswith("zh") else lang,
                "speaker": speaker, "voice": voice or speaker,
                "source": source_note, "t_start": round(a, 3), "t_end": round(b, 3),
            })
            made += 1
    mpath = out_dir / "manifest.jsonl"
    with mpath.open("w", encoding="utf-8") as f:
        for r in manifest:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    durations = [(r["t_end"] - r["t_start"]) for r in manifest]
    return {"ok": True, "wav": str(wav_path), "corpus": str(out_dir), "clips": made,
            "skipped": skipped, "segments": len(trans["segments"]),
            "total_seconds": round(sum(durations), 2),
            "avg_seconds": round(sum(durations) / max(1, len(durations)), 2),
            "detected_language": trans.get("detected_language"), "manifest": str(mpath),
            "note": "真实录音已切片；仍建议人工校对每句 txt，背景音乐/多人声会影响训练质量。"}


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Amika 真实语料采集（内录 + 本地 Whisper 转写 + 切片）")
    ap.add_argument("action", choices=["record", "transcribe", "build", "all", "eval"])
    ap.add_argument("--seconds", type=float, default=60.0)
    ap.add_argument("--out", default="data/real_ref.wav")
    ap.add_argument("--wav", default=None)
    ap.add_argument("--corpus", default="data/speech_real_tv")
    ap.add_argument("--lang", default="zh")
    ap.add_argument("--voice", default="longnv")
    ap.add_argument("--speaker", default="real_ref")
    ap.add_argument("--prefix", default="real")
    ap.add_argument("--device", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--binary", default=None)
    args = ap.parse_args(argv)
    wav = args.wav or args.out
    if args.action == "record":
        res = record_loopback(args.seconds, args.out, device=args.device)
    elif args.action == "transcribe":
        res = transcribe_wav(wav, lang=args.lang, model=args.model, binary=args.binary)
    elif args.action == "build":
        res = build_corpus_from_recording(wav, args.corpus, lang=args.lang, voice=args.voice,
                                          speaker=args.speaker, prefix=args.prefix,
                                          model=args.model, binary=args.binary)
    elif args.action == "all":
        rec = record_loopback(args.seconds, args.out, device=args.device)
        res = build_corpus_from_recording(args.out, args.corpus, lang=args.lang, voice=args.voice,
                                          speaker=args.speaker, prefix=args.prefix,
                                          model=args.model, binary=args.binary)
        res["recording"] = rec
    else:
        x, sr = _read_wav_pcm16(wav)
        res = se.evaluate_audio(x, sr)
        res["wav"] = str(wav)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())