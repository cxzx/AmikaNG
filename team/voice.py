"""成员语音：说话（TTS）与听见（STT），每人一副不一样的音色（2026-12-27）。

设计取舍（本机 GTX1050 3GB / 4.8GB 可用内存，不能再挂大模型）：
* 说话：Windows 自带 SAPI 中文音色（Kangkang 男 / Huihui 女 / Yaoyao 女），
  再用 numpy 做**基频+共振峰偏移（SOLA 变速保时）与频谱倾斜**，把 3 个底音
  拆成 29 副可区分的嗓子；离线、零成本、不吃显存。
* 听见：优先 vosk 离线中文小模型（本地私有，不外发）；没装则退回「录成 wav
  交给上层转写」的模式，绝不把老板的声音偷偷传出去。
* 每个成员一张嗓音卡：D:\\AmikaNG\\memory\\team\\voices\\<id>.json，
  由性别 + 性格 + 出身地口音倾向决定，改一次就固定。
* 对老板说话：成员在回复里写 [[speak:要说的话]]，调度器合成到
  D:\\AmikaNG\\artifacts\\voice\\outbox\\ 并记 journal；老板在语音会话里时直接播。

命令行：
    python voice.py profile <id>          # 看某人的嗓音卡
    python voice.py all                   # 29 副嗓子一览（含量化差异）
    python voice.py say <id> "<文本>"      # 合成并播放
    python voice.py file <id> "<文本>"     # 只合成到文件，返回路径
    python voice.py hear 6                # 录 6 秒并转写
    python voice.py test                  # 自检：音色差异 + 麦克风 + STT
"""

from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PY = sys.executable
VOICE_DIR = Path(r"D:\AmikaNG\memory\team\voices")
OUTBOX = Path(r"D:\AmikaNG\artifacts\voice\outbox")
MODELS = Path(r"D:\AmikaNG\models")
JOURNAL = HERE / "logs" / "journal.jsonl"

SAPI_MALE = "Microsoft Kangkang"
SAPI_FEMALE = ["Microsoft Huihui", "Microsoft Yaoyao"]

# 性别 → 底音；其余靠 pitch/formant/tilt/rate 拉开
def _base_voice(mid: str, gender: str) -> str:
    if gender == "女":
        # 两个女声按 id 稳定二选一，避免 10 个人一个嗓子
        h = sum(ord(c) for c in mid)
        return SAPI_FEMALE[h % len(SAPI_FEMALE)]
    return SAPI_MALE


def profile(mid: str) -> dict:
    """嗓音卡：同一个人永远同一副嗓子。目标基频按性别均匀铺开，避免又尖又假。"""
    import life
    import persona

    p = VOICE_DIR / f"{mid}.json"
    if p.exists():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if raw.get("base") and raw.get("target_f0"):
                return raw
        except Exception:  # noqa: BLE001
            pass
    g = life.gender(mid)
    pers = persona.P.get(mid, {})
    ids = [m for m in life.SEEDS if life.gender(m) == g]
    k = ids.index(mid) if mid in ids else 0
    n = max(1, len(ids) - 1)
    # 不做实测校准：本机 SAPI 音频上自相关/HPS 都会被谐波带跑（男声 110 读成 290），
    # 用确定性半音偏移更可靠——底音不同 + 偏移不同，人与人就分得开。
    if g == "女":
        semi = round(-3.4 + 5.6 * (k / n), 2)      # 女声整体压低，落回自然区
    else:
        semi = round(-3.2 + 3.4 * (k / n), 2)      # 男声上下浮动约 ±1.7 半音
    tilt = round((float(pers.get("o", 0.5)) - 0.5) * 0.5
                 - (float(pers.get("c", 0.5)) - 0.5) * 0.3, 3)
    formant_dev = round(1.0 + ((_seed_num(mid) - 0.5) * 0.06), 3)
    prof = {
        "id": mid,
        "base": _base_voice(mid, g),
        "gender": g,
        "semi": semi,
        "formant_dev": formant_dev,
        "tilt": tilt,
        "rate": (1 if float(pers.get("e", 0.5)) > 0.66 else (-1 if float(pers.get("e", 0.5)) < 0.34 else 0)),
        "volume": 90,
    }
    VOICE_DIR.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(prof, ensure_ascii=False, indent=1), encoding="utf-8")
    return prof


def _seed_num(mid: str) -> float:
    import hashlib
    h = hashlib.sha256(mid.encode("utf-8")).hexdigest()
    return int(h[:8], 16) / 0xFFFFFFFF


_CALIB = VOICE_DIR / "_calib.json"


def _f0(x: np.ndarray, sr: int, lo: int = 70, hi: int = 420) -> float:
    """基频估计：谐波积谱（HPS）。

    自相关在本机 SAPI 音频上会锁到 3 倍谐波（男声 110Hz 被读成 378Hz），
    审计表因此全错；HPS 对谐波结构更稳，且对不同嗓音是单调一致的。
    """
    x = x - x.mean()
    n = 8192
    if len(x) < n:
        n = 1 << max(10, int(np.floor(np.log2(len(x)))))
        if len(x) < 1024:
            return 0.0
    # 取能量最大的一段
    best, best_e = 0, -1.0
    for s in range(0, max(1, len(x) - n), max(1, n // 2)):
        e = float(np.sum(x[s:s + n] ** 2))
        if e > best_e:
            best, best_e = s, e
    if best_e <= 1e-9:
        return 0.0
    seg = x[best:best + n] * np.hanning(n)
    sp = np.abs(np.fft.rfft(seg))
    f = np.fft.rfftfreq(n, 1.0 / sr)
    h = sp.copy()
    for k in (2, 3, 4):
        d = np.zeros_like(sp)
        d[::k] = sp[::k]
        h = h * d
    mask = (f >= lo) & (f <= hi)
    if not mask.any():
        return 0.0
    idx = np.argmax(h[mask])
    freq = float(f[mask][idx])
    # 抛物线插值细化
    pos = int(np.where(mask)[0][idx])
    if 0 < pos < len(sp) - 1:
        a, b, c = float(h[pos - 1]), float(h[pos]), float(h[pos + 1])
        den = a - 2 * b + c
        if abs(den) > 1e-9:
            freq += 0.5 * (a - c) / den * float(f[1] - f[0])
    return freq


def _base_f0(voice: str) -> float:
    """量一次底音的基频并缓存，之后换算成目标基频用。"""
    cache = {}
    if _CALIB.exists():
        try:
            cache = json.loads(_CALIB.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            cache = {}
    if voice in cache and cache[voice] > 60:
        return float(cache[voice])
    tmp = Path(tempfile.gettempdir()) / f"amika_calib_{abs(hash(voice))}.wav"
    _sapi_wav("今天天气不错，我们开始吧。", voice, 0, tmp, 90)
    x, sr = _read_wav(tmp)
    f = _f0(x, sr)
    if f <= 60:
        f = 200.0 if "Huihui" in voice or "Yaoyao" in voice or "Zira" in voice or "Irina" in voice else 120.0
    cache[voice] = round(f, 1)
    try:
        _CALIB.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.unlink()
    except OSError:
        pass
    return float(cache[voice])


# ---------------------------------------------------------------- 合成
def _sapi_wav(text: str, voice: str, rate: int, out: Path, volume: int = 90) -> None:
    """用 Windows SAPI 合成到 wav（文本走临时文件，避免引号/换行把命令打断）。"""
    txt = Path(tempfile.gettempdir()) / f"amika_tts_{os.getpid()}_{int(time.time()*1000)}.txt"
    txt.write_text(text, encoding="utf-8")
    ps = f"""
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SelectVoice('{voice}')
$s.Rate = {int(rate)}
$s.Volume = {int(volume)}
$s.SetOutputToWaveFile('{out}')
$s.Speak([System.IO.File]::ReadAllText('{txt}', [System.Text.Encoding]::UTF8))
$s.SetOutputToNull()
$s.Dispose()
"""
    script = Path(tempfile.gettempdir()) / f"amika_tts_{os.getpid()}.ps1"
    script.write_text(ps, encoding="utf-8-sig")
    r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore")
    if r.returncode != 0 or not out.exists():
        raise RuntimeError(f"SAPI 合成失败：{r.stderr[:300]}")
    for f in (txt, script):
        try:
            f.unlink()
        except OSError:
            pass


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    w = wave.open(str(path), "rb")
    fr, n, ch, sw = w.getframerate(), w.getnframes(), w.getnchannels(), w.getsampwidth()
    raw = w.readframes(n)
    w.close()
    if sw == 2:
        a = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sw == 4:
        a = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        a = np.frombuffer(raw, dtype=np.uint8).astype(np.float32)
        a = (a - 128.0) / 128.0
    if ch > 1:
        a = a.reshape(-1, ch).mean(axis=1)
    return a, fr


def _write_wav(path: Path, x: np.ndarray, sr: int) -> None:
    y = np.clip(x, -1.0, 1.0)
    data = (y * 32767.0).astype(np.int16)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes(data.tobytes())


def _resample(x: np.ndarray, factor: float) -> np.ndarray:
    if abs(factor - 1.0) < 1e-6 or len(x) < 8:
        return x
    n_out = max(1, int(len(x) / factor))
    idx = np.linspace(0, len(x) - 1, n_out)
    i0 = np.floor(idx).astype(np.int64)
    i1 = np.minimum(i0 + 1, len(x) - 1)
    w = (idx - i0).astype(np.float32)
    return (x[i0] * (1 - w) + x[i1] * w).astype(np.float32)


def _sola_stretch(x: np.ndarray, factor: float, frame: int = 1024, overlap: int = 256,
                  search: int = 64) -> np.ndarray:
    """保时变速：SOLA。factor>1 → 拉长（配 _resample 用于变调不变速）。"""
    if abs(factor - 1.0) < 1e-4 or len(x) < frame * 2:
        return x
    hop_a = frame - overlap
    hop_s = max(1, int(round(hop_a * factor)))
    out_len = int(len(x) * factor) + frame
    out = np.zeros(out_len + frame, dtype=np.float32)
    win = np.hanning(frame).astype(np.float32)
    norm = np.zeros(out_len + frame, dtype=np.float32)
    pos_a, pos_s = 0, 0
    while pos_a + frame < len(x) and pos_s + frame < len(out):
        seg = x[pos_a:pos_a + frame]
        if pos_s == 0:
            out[pos_s:pos_s + frame] += seg * win
            norm[pos_s:pos_s + frame] += win
        else:
            # 在 ±search 内找与已有输出最对齐的位置
            best, best_k = -1e9, 0
            for k in range(-search, search + 1, 4):
                s = pos_s + k
                if s < 0 or s + frame > len(out):
                    continue
                ref = out[s:s + frame]
                m = ref * win
                c = float(np.dot(seg * win, m)) / (np.linalg.norm(seg * win) * np.linalg.norm(m) + 1e-9)
                if c > best:
                    best, best_k = c, k
            s = max(0, min(pos_s + best_k, len(out) - frame - 1))
            out[s:s + frame] += seg * win
            norm[s:s + frame] += win
            pos_s = s
        pos_a += hop_a
        pos_s += hop_s
    ok = norm > 1e-4
    out[ok] /= norm[ok]
    return out[:int(len(x) * factor)].astype(np.float32)


def _tilt(x: np.ndarray, amount: float) -> np.ndarray:
    """一阶倾斜滤波：正数更亮，负数更暗。"""
    if abs(amount) < 1e-3:
        return x
    a = 0.86 if amount > 0 else 0.55
    y = np.empty_like(x)
    acc = 0.0
    for i in range(len(x)):          # 递归但只有一阶，22050Hz 下 3 秒可接受
        acc = a * acc + (1 - a) * x[i]
        y[i] = x[i] + amount * (x[i] - acc)
    return y


def synth(mid: str, text: str, out: Path | None = None, lang: str = "zh") -> Path:
    """合成某成员的一句话，返回 wav 路径。音色按嗓音卡固定；外语自动换对应底音。"""
    import lang as _lang

    prof = profile(mid)
    text = _clean(text)
    if not text:
        raise SystemExit("没有要说的内容")
    lang = (lang or "zh").lower()
    if lang == "zh":
        base = prof["base"]
    else:
        base = _lang.sapi_voice(lang, prefer_male=(prof.get("gender") == "男"))
    semi = float(prof.get("semi", 0.0))
    formant = float(prof.get("formant_dev", 1.0))
    tmp = Path(tempfile.gettempdir()) / f"amika_raw_{mid}_{int(time.time()*1000)}.wav"
    _sapi_wav(text, base, int(prof.get("rate", 0)), tmp, int(prof.get("volume", 90)))
    x, sr = _read_wav(tmp)
    factor = (2.0 ** (semi / 12.0)) * formant
    # 先保时拉伸，再重采样：音高/共振峰按 factor 变，时长基本不变
    y = _sola_stretch(x, factor)
    y = _resample(y, factor)
    y = _tilt(y, float(prof.get("tilt", 0)))
    y = y / (np.max(np.abs(y)) + 1e-6) * 0.92
    if out is None:
        out = OUTBOX / f"{time.strftime('%Y%m%d-%H%M%S')}-{mid}-{lang}.wav"
    _write_wav(out, y, sr)
    try:
        tmp.unlink()
    except OSError:
        pass
    _journal("voice_say", member=mid, chars=len(text), lang=lang, out=str(out))
    return out


def play(path: Path, block: bool = True) -> None:
    import winsound
    flags = winsound.SND_FILENAME | (0 if block else winsound.SND_ASYNC)
    winsound.PlaySound(str(path), flags)


def say(mid: str, text: str, lang: str = "zh") -> Path:
    out = synth(mid, text, lang=lang)
    play(out)
    return out


def _clean(text: str) -> str:
    t = re.sub(r"```.*?```", " ", text or "", flags=re.S)
    t = re.sub(r"`[^`]*`", " ", t)
    t = re.sub(r"[#*_>\[\]]", " ", t)
    t = re.sub(r"\s+", " ", t)
    return t.strip()[:400]


def _journal(event: str, **kw) -> None:
    try:
        JOURNAL.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "event": event}
        rec.update(kw)
        with JOURNAL.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- 听见
def record(seconds: float = 6.0, sr: int = 16000, silence_stop: bool = True,
           threshold: float = 0.012) -> Path:
    """从麦克风录音；静音 1.2 秒自动收尾。返回 wav。"""
    import sounddevice as sd
    frames: list[np.ndarray] = []
    block = int(sr * 0.1)
    silent_blocks = 0
    max_blocks = int(seconds / 0.1)

    def cb(indata, _frames, _t, status):  # noqa: ANN001
        frames.append(indata.copy())

    with sd.InputStream(samplerate=sr, channels=1, dtype="float32", blocksize=block,
                        callback=cb, device=None):
        t0 = time.time()
        while time.time() - t0 < seconds + 8:
            time.sleep(0.1)
            if len(frames) >= max_blocks:
                break
            if silence_stop and frames:
                last = frames[-1]
                rms = float(np.sqrt((last ** 2).mean()))
                silent_blocks = silent_blocks + 1 if rms < threshold else 0
                if len(frames) > 8 and silent_blocks >= 12:
                    break
    if not frames:
        raise RuntimeError("没有录到音频（麦克风被占用？）")
    x = np.concatenate(frames).reshape(-1)
    out = Path(tempfile.gettempdir()) / f"amika_hear_{int(time.time()*1000)}.wav"
    _write_wav(out, x, sr)
    _journal("voice_record", seconds=round(len(x) / sr, 2), out=str(out))
    return out


def transcribe(path: Path, lang: str = "auto") -> str:
    """离线转写。每个语种一个 vosk 小模型；子进程跑，转写完就释放内存。"""
    import lang as _lang

    codes = ["zh", "en", "ru"] if lang == "auto" else [lang]
    for code in codes:
        try:
            txt = _stt_once(path, code)
        except Exception:  # noqa: BLE001
            continue
        if txt and len(txt) >= 2:
            return txt
    raise RuntimeError(f"没有可用的离线模型能转写（试过 {codes}）；先 python lang.py fetch <语种>")


def _stt_once(path: Path, code: str) -> str:
    model_dir = Path(rf"D:\AmikaNG\models\vosk-{code}")
    if not model_dir.exists():
        raise RuntimeError(f"缺少离线模型：{model_dir}")
    r = subprocess.run([PY, str(Path(__file__).resolve()), "_stt", str(path), code],
                       capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=600)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout or "stt 失败")[:300])
    return (r.stdout or "").strip().splitlines()[-1].strip() if r.stdout.strip() else ""


def _stt_worker(path: str, code: str) -> int:
    import vosk  # type: ignore

    vosk.SetLogLevel(-1)
    model = vosk.Model(str(Path(rf"D:\AmikaNG\models\vosk-{code}")))
    wf = wave.open(path, "rb")
    rec = vosk.KaldiRecognizer(model, wf.getframerate())
    parts = []
    while True:
        data = wf.readframes(4000)
        if not data:
            break
        if rec.AcceptWaveform(data):
            parts.append(json.loads(rec.Result()).get("text", ""))
    parts.append(json.loads(rec.FinalResult()).get("text", ""))
    wf.close()
    txt = "".join(parts).replace(" ", "").strip()
    print(txt)
    return 0


def hear(seconds: float = 6.0, lang: str = "auto") -> str:
    wav = record(seconds)
    txt = transcribe(wav, lang)
    _journal("voice_hear", text=txt[:120], lang=lang)
    return txt


# ---------------------------------------------------------------- CLI
def main(argv: list[str]) -> int:
    cmd = argv[1] if len(argv) > 1 else "all"
    if cmd == "all":
        for mid in _roster():
            p = profile(mid)
            formant = float(p.get("formant_dev", p.get("formant", 1.0)))
            f = (2 ** (p["semi"] / 12.0)) * formant
            print(f"{mid:<9} {p['base'].replace('Microsoft ','')}  半音 {p['semi']:+.2f}  "
                  f"共振峰 {formant:.3f}  倾斜 {p['tilt']:+.2f}  实际 f={f:.3f}")
        return 0
    if cmd == "profile":
        print(json.dumps(profile(argv[2]), ensure_ascii=False, indent=1))
        return 0
    if cmd == "say":
        p = say(argv[2], argv[3], argv[4] if len(argv) > 4 else "zh")
        print(p)
        return 0
    if cmd == "file":
        print(synth(argv[2], argv[3], lang=argv[4] if len(argv) > 4 else "zh"))
        return 0
    if cmd == "hear":
        print(hear(float(argv[2]) if len(argv) > 2 else 6.0,
                   argv[3] if len(argv) > 3 else "auto"))
        return 0
    if cmd == "_stt":
        return _stt_worker(argv[2], argv[3])
    print(__doc__)
    return 2


def _roster() -> list[str]:
    try:
        raw = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
        ms = raw if isinstance(raw, list) else raw.get("members", [])
        return [str(m["id"]) for m in ms if isinstance(m, dict) and m.get("id")]
    except Exception:  # noqa: BLE001
        return []


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))