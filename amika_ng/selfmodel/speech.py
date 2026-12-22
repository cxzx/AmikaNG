"""Amika 自研发声学模型 + 微型神经声码器（0.25.0 阶段 1 原型）。

架构（全部原创、纯 NumPy，无任何开源模型权重/代码）：
    文本 → 字符/音节单元（特征 26 维）
         → 自研声学头 MLP（26→48→12）：预测音高、共振峰、时长、能量、噪声、停顿
         → 自研神经声码器 MLP（12→32→28）：预测 24 个谐波幅度 + 4 个噪声带增益
         → 自研源-滤波波形合成（谐波振荡器 + 噪声混合 + 包络）→ 16k 单声道 WAV

诚实边界：
    这是阶段 1 原型，权重由自研合成教师信号训练，参数量约 3 千；能证明
    「自研超模型体系不再依赖 Piper/Windows 语音即可直接产出波形」，
    但音质仍是机器人/原型级，不是真人级神经语音大模型。真人级需要真实多语言
    语音语料 + 更大声学模型与声码器训练，当前未宣称完成。
"""
from __future__ import annotations
from .. import selfwin

import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Optional

import numpy as np

from ..selfvoice import SR, write_wav as _write_wav
from ..selfvoice import _is_cjk, _VOWELS, _VOWEL_ORDER, _LATIN_VOWEL, _LATIN_CONSONANT

_PINYIN_CACHE: Optional[dict[str, str]] = None
_CYRILLIC_VOWELS = {"а": "a", "е": "e", "ё": "o", "и": "i", "о": "o", "у": "u", "ы": "i", "э": "e", "ю": "u", "я": "a"}
# 俄语辅音粗分类：擦音/鼻音/边音与流音/塞音，供自研声学特征区分起音类型
_CYRILLIC_FRICATIVES = set("фвсзшжщхцч")
_CYRILLIC_NASALS = set("мн")
_CYRILLIC_LIQUIDS = set("лр")
_CYRILLIC_SILENT = set("ъьй")
_FRICATIVE_INITIALS = ("zh", "ch", "sh", "j", "q", "x", "z", "c", "s", "f", "h")


def pinyin_readings() -> dict[str, str]:
    global _PINYIN_CACHE
    if _PINYIN_CACHE is None:
        try:
            raw = json.loads((Path(__file__).resolve().parent / "builtin" / "pinyin.json").read_text(encoding="utf-8"))
            _PINYIN_CACHE = dict(raw.get("readings") or {})
        except Exception:
            _PINYIN_CACHE = {}
    return _PINYIN_CACHE


def split_pinyin(base: str) -> tuple[str, str]:
    b = str(base or "").lower()
    for ini in ("zh", "ch", "sh"):
        if b.startswith(ini):
            return ini, b[len(ini):]
    if b and b[0] in "bpmfdtnlgkhjqxrzcsyw":
        return b[0], b[1:]
    return "", b


def _cjk_units(ch: str) -> list[dict]:
    raw = pinyin_readings().get(ch)
    if not raw:
        code = ord(ch)
        return [{"ch": ch, "vowel": _VOWEL_ORDER[(code // 7) % len(_VOWEL_ORDER)],
                 "onset": "s" if code % 5 == 0 else ("h" if code % 5 == 1 else ""),
                 "ms": 105.0 + (code % 3) * 12.0, "pause": False, "py_known": False,
                 "tone": (code % 4) + 1}]
    base, tone = raw[:-1], int(raw[-1]) if raw[-1].isdigit() else 5
    initial, final = split_pinyin(base)
    vowels = [c for c in final if c in "aoeiuv"]
    if not vowels:
        vowels = ["a"]
    onset = ""
    if initial in _FRICATIVE_INITIALS:
        onset = "s"
    elif initial:
        onset = "p"  # 塞音/鼻音/边音/半元音起音
    per = max(55.0, min(110.0, 100.0 / len(vowels)))
    units = []
    for j, v in enumerate(vowels):
        units.append({
            "ch": ch, "vowel": v, "onset": onset if j == 0 else "", "ms": per,
            "pause": False, "py": base, "tone": tone, "initial": initial, "final": final,
            "is_first": j == 0, "is_last": j == len(vowels) - 1,
            "has_nasal": final.endswith("n"), "py_known": True,
        })
    return units

INPUT_DIM = 32
HIDDEN = 48
ACOUSTIC_DIM = 12
VOC_HIDDEN = 32
HARMONICS = 24
NOISE_BANDS = 4
WEIGHTS_FILE = "speech.npz"
META_FILE = "speech_meta.json"

TRAIN_TEXTS = [
    "你好，我是 AmikaNG，东方青龙。",
    "今天天气真好！我们开始训练自研语音模型吧。",
    "别难过，慢慢来，我会一直陪着你。",
    "警告：检测到系统异常，请立即检查。",
    "从前有一座山，山里有座庙。",
    "Hello, this is Amika self-developed speech.",
    "Привет, это Амика, я тебя слышу.",
    "Привет! Как дела? Сегодня хорошая погода.",
    "1234567890，测试数字和标点。",
    "唔该晒，你系唔系知道点解佢冇嚟？",
    " makan  minum  tidur  selamat pagi ",
    "Bonjour, merci beaucoup. Ça va très bien!",
    "Hola, ¿cómo estás? Muy bien, gracias.",
    "こんにちは、元気ですか。",
    "안녕하세요, 반갑습니다.",
]


def builtin_paths(base_dir: Optional[str | Path] = None) -> dict[str, Path]:
    d = Path(base_dir) if base_dir else Path(__file__).resolve().parent / "builtin"
    return {"dir": d, "weights": d / WEIGHTS_FILE, "meta": d / META_FILE}


# --------------------------------------------------------------------------- 文本单元
_KANA_ROWS = {
    "あ": ("", "a"), "い": ("", "i"), "う": ("", "u"), "え": ("", "e"), "お": ("", "o"),
    "か": ("k", "a"), "き": ("k", "i"), "く": ("k", "u"), "け": ("k", "e"), "こ": ("k", "o"),
    "さ": ("s", "a"), "し": ("s", "i"), "す": ("s", "u"), "せ": ("s", "e"), "そ": ("s", "o"),
    "た": ("t", "a"), "ち": ("t", "i"), "つ": ("t", "u"), "て": ("t", "e"), "と": ("t", "o"),
    "な": ("n", "a"), "に": ("n", "i"), "ぬ": ("n", "u"), "ね": ("n", "e"), "の": ("n", "o"),
    "は": ("h", "a"), "ひ": ("h", "i"), "ふ": ("f", "u"), "へ": ("h", "e"), "ほ": ("h", "o"),
    "ま": ("m", "a"), "み": ("m", "i"), "む": ("m", "u"), "め": ("m", "e"), "も": ("m", "o"),
    "や": ("y", "a"), "ゆ": ("y", "u"), "よ": ("y", "o"),
    "ら": ("l", "a"), "り": ("l", "i"), "る": ("l", "u"), "れ": ("l", "e"), "ろ": ("l", "o"),
    "わ": ("w", "a"), "を": ("", "o"),
    "が": ("g", "a"), "ぎ": ("g", "i"), "ぐ": ("g", "u"), "げ": ("g", "e"), "ご": ("g", "o"),
    "ざ": ("z", "a"), "じ": ("z", "i"), "ず": ("z", "u"), "ぜ": ("z", "e"), "ぞ": ("z", "o"),
    "だ": ("d", "a"), "ぢ": ("d", "i"), "づ": ("d", "u"), "で": ("d", "e"), "ど": ("d", "o"),
    "ば": ("b", "a"), "び": ("b", "i"), "ぶ": ("b", "u"), "べ": ("b", "e"), "ぼ": ("b", "o"),
    "ぱ": ("p", "a"), "ぴ": ("p", "i"), "ぷ": ("p", "u"), "ぺ": ("p", "e"), "ぽ": ("p", "o"),
    "ぁ": ("", "a"), "ぃ": ("", "i"), "ぅ": ("", "u"), "ぇ": ("", "e"), "ぉ": ("", "o"),
    "ゃ": ("y", "a"), "ゅ": ("y", "u"), "ょ": ("y", "o"), "ゔ": ("v", "u"),
}


def _ja_kana_text(text: str) -> str:
    """日语汉字/片假名尽量转为平假名读音；转换失败时保留原字符。"""
    raw = str(text or "")
    try:
        import pykakasi  # type: ignore
        kks = pykakasi.kakasi()
        return "".join(item.get("hira") or item.get("orig") or "" for item in kks.convert(raw))
    except Exception:
        return "".join(chr(ord(c) + 0x60) if "\u30a1" <= c <= "\u30f6" else c for c in raw)



def text_units(text: str, lang: str = "zh") -> list[dict]:
    """与自研兜底引擎一致的文本→音节/停顿单元，但保留原字符供声学特征使用。

    lang="ja" 时先把汉字转为假名读音并按五十音映射元音/辅音起音；其余语言复用
    拉丁/西里尔/中文拼音前端，避免日语汉字被误当作中文拼音。
    """
    units: list[dict] = []
    pending_onset = ""
    is_ja = str(lang or "").lower().startswith("ja")
    raw_text = _ja_kana_text(text) if is_ja else str(text or "")
    for ch in raw_text:
        if ch in "，,、；;：:":
            units.append({"ch": ch, "vowel": "", "onset": "", "ms": 120.0, "pause": True})
            pending_onset = ""
        elif ch in "。！？!?.":
            units.append({"ch": ch, "vowel": "", "onset": "", "ms": 230.0, "pause": True})
            pending_onset = ""
        elif ch in " \t\r\n":
            units.append({"ch": " ", "vowel": "", "onset": "", "ms": 70.0, "pause": True})
            pending_onset = ""
        elif is_ja and ch in _KANA_ROWS:
            onset_k, vow = _KANA_ROWS[ch]
            units.append({"ch": ch, "vowel": vow, "onset": pending_onset or onset_k,
                          "ms": 86.0, "pause": False, "tone": 1, "py_known": True,
                          "has_nasal": ("n" in (pending_onset or onset_k))})
            pending_onset = ""
        elif is_ja and ch == "っ":
            pending_onset = pending_onset or "t"
        elif is_ja and ch == "ん":
            units.append({"ch": ch, "vowel": "u", "onset": "n",
                          "ms": 62.0, "pause": False, "tone": 1, "py_known": True,
                          "has_nasal": True})
            pending_onset = ""
        elif is_ja and ch == "ー":
            vow = units[-1].get("vowel") if units else "a"
            units.append({"ch": ch, "vowel": vow or "a", "onset": "",
                          "ms": 78.0, "pause": False, "tone": 1, "py_known": True})
            pending_onset = ""
        elif _is_cjk(ch):
            for u in _cjk_units(ch):
                if pending_onset and not u.get("onset"):
                    u = dict(u); u["onset"] = pending_onset
                units.append(u)
            pending_onset = ""
        else:
            low = ch.lower()
            if low in _LATIN_VOWEL:
                units.append({"ch": ch, "vowel": _LATIN_VOWEL[low], "onset": pending_onset,
                              "ms": 92.0, "pause": False, "tone": 1, "py_known": True})
                pending_onset = ""
            elif low in _LATIN_CONSONANT:
                pending_onset = pending_onset or low
            elif low in _CYRILLIC_VOWELS:
                units.append({"ch": ch, "vowel": _CYRILLIC_VOWELS[low], "onset": pending_onset,
                              "ms": 92.0, "pause": False, "tone": 1, "py_known": True,
                              "has_nasal": ("n" in pending_onset)})
                pending_onset = ""
            elif low in _CYRILLIC_FRICATIVES:
                pending_onset = pending_onset or "s"
            elif low in _CYRILLIC_NASALS:
                pending_onset = pending_onset or "n"
            elif low in _CYRILLIC_LIQUIDS:
                pending_onset = pending_onset or "l"
            elif "\u0400" <= ch <= "\u04ff":
                if low not in _CYRILLIC_SILENT:
                    pending_onset = pending_onset or "t"
            elif low.isdigit():
                units.append({"ch": ch, "vowel": "i", "onset": "", "ms": 85.0, "pause": False, "tone": 1, "py_known": True})
            else:
                units.append({"ch": ch, "vowel": "a", "onset": "", "ms": 80.0, "pause": False, "tone": 1, "py_known": True})
    if not units and str(text or "").strip():
        units.append({"ch": "a", "vowel": "a", "onset": "", "ms": 100.0, "pause": False})
    return units


def _char_class(ch: str) -> int:
    if _is_cjk(ch):
        return 0
    low = ch.lower()
    if low in _LATIN_VOWEL:
        return 1
    if low in _LATIN_CONSONANT:
        return 2
    if ch.isdigit():
        return 3
    if ch in "，,、；;：:":
        return 4
    if ch in "。！？!?.":
        return 5
    if ch in " \t\r\n":
        return 6
    return 7


def unit_features(units: list[dict], idx: int) -> np.ndarray:
    u = units[idx]
    ch = str(u.get("ch") or "a")
    prev_ch = str(units[idx - 1].get("ch") or "") if idx > 0 else ""
    next_ch = str(units[idx + 1].get("ch") or "") if idx + 1 < len(units) else ""
    f = np.zeros(INPUT_DIM, dtype=np.float64)
    cls = _char_class(ch)
    if cls < 8:
        f[cls] = 1.0
    # 8-10：句首/句末/位置
    prev_end = (idx == 0) or (prev_ch in "。！？!?.\n")
    next_end = (idx + 1 >= len(units)) or (next_ch in "。！？!?.\n")
    f[8] = 1.0 if prev_end else 0.0
    f[9] = idx / max(1, len(units) - 1)
    f[10] = 1.0 if next_end else 0.0
    code = ord(ch[0])
    # 11-14：声调/重音 one-hot（优先真实拼音声调 1-4）
    tone = int(u.get("tone") or ((code % 4) + 1)) - 1
    if 0 <= tone < 4:
        f[11 + tone] = 1.0
    # 15-20：元音 one-hot
    vowel = str(u.get("vowel") or "")
    if vowel in _VOWEL_ORDER:
        f[15 + _VOWEL_ORDER.index(vowel)] = 1.0
    # 21：是否有辅音起音；22-24：哈希特征；25 bias
    f[21] = 1.0 if str(u.get("onset") or "") else 0.0
    f[22] = (code % 97) / 96.0
    f[23] = (code % 13) / 12.0
    f[24] = 1.0 if next_ch in "，,、；;：:。！？!?." else 0.0
    f[25] = 1.0
    # 26-31：阶段2 拼音/多语言特征
    ini = str(u.get("initial") or "")
    onset = str(u.get("onset") or "")
    f[26] = 1.0 if (ini in _FRICATIVE_INITIALS or ("s" in onset)) else 0.0
    f[27] = 1.0 if (onset and not f[26]) else 0.0
    f[28] = 1.0 if u.get("is_first", True) else 0.0
    f[29] = 1.0 if u.get("is_last", True) else 0.0
    f[30] = 1.0 if u.get("has_nasal") else 0.0
    f[31] = 1.0 if u.get("py_known") else 0.0
    return f


# --------------------------------------------------------------------------- 教师目标
def _tone_contour(ch: str, base: float, tone: Optional[int] = None) -> tuple[float, float]:
    t = int(tone) if tone is not None else (((ord(ch[0]) % 4) + 1) if ch else 5)
    if t == 1:
        return base * 1.10, base * 1.08
    if t == 2:
        return base * 0.96, base * 1.16
    if t == 3:
        return base * 0.94, base * 0.90
    if t == 4:
        return base * 1.14, base * 0.88
    return base * 1.0, base * 0.98


def teacher_acoustic(units: list[dict], idx: int) -> np.ndarray:
    """合成教师信号（归一化到 0..1）——与自研兜底引擎同一套声学先验，供小模型学习。"""
    u = units[idx]
    out = np.zeros(ACOUSTIC_DIM, dtype=np.float64)
    if u.get("pause"):
        out[5] = 0.0
        out[6] = float(u.get("ms") or 100.0) / 300.0
        out[11] = 1.0
        return out
    ch = str(u.get("ch") or "a")
    f0s, f0e = _tone_contour(ch, 125.0, u.get("tone"))
    f1, f2, f3 = _VOWELS.get(str(u.get("vowel") or "a"), _VOWELS["a"])
    out[0] = f0s / 300.0
    out[1] = f0e / 300.0
    out[2] = f1 / 3500.0
    out[3] = f2 / 3500.0
    out[4] = f3 / 3500.0
    out[5] = 0.32
    out[6] = float(u.get("ms") or 100.0) / 300.0
    onset = str(u.get("onset") or "")
    out[7] = 0.45 if (onset == "s" or onset in _FRICATIVE_INITIALS) else (0.15 if onset else 0.0)
    out[8] = 0.08
    out[9] = 0.35
    out[10] = 0.45
    out[11] = 0.0
    return np.clip(out, 0.0, 1.0)


def teacher_vocoder(ac: np.ndarray) -> np.ndarray:
    """声学参数 → 谐波增益(24)+噪声带增益(4)，归一化目标。"""
    f0 = max(60.0, float(ac[0]) * 300.0)
    f1, f2, f3 = float(ac[2]) * 3500.0, float(ac[3]) * 3500.0, float(ac[4]) * 3500.0
    harm = np.zeros(HARMONICS, dtype=np.float64)
    if ac[11] > 0.5 or ac[5] <= 1e-6:
        return np.concatenate([harm, np.zeros(NOISE_BANDS, dtype=np.float64)])
    for k in range(1, HARMONICS + 1):
        fk = k * f0
        w = (1.0 / (1.0 + ((fk - f1) / 95.0) ** 4)
             + 0.70 / (1.0 + ((fk - f2) / 130.0) ** 4)
             + 0.42 / (1.0 + ((fk - f3) / 190.0) ** 4)
             + 0.10 / (1.0 + ((fk - 3500.0) / 1800.0) ** 2))
        w *= (1.0 / (1.0 + (fk / 4200.0) ** 2)) * (1.0 / (k ** 0.55))
        harm[k - 1] = max(0.0, w)
    s = float(harm.sum())
    if s > 1e-9:
        harm /= s
    n = float(ac[7])
    noise = np.array([0.40 * n, 0.30 * n, 0.20 * n, 0.10 * n], dtype=np.float64)
    return np.concatenate([harm, noise])


# --------------------------------------------------------------------------- 小模型
def _sigmoid(x: np.ndarray) -> np.ndarray:
    x = np.clip(x, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-x))


def _init_weights(rng: np.random.Generator) -> dict[str, np.ndarray]:
    return {
        "W1": rng.normal(0, math.sqrt(2.0 / INPUT_DIM), (INPUT_DIM, HIDDEN)),
        "b1": np.zeros(HIDDEN),
        "W2": rng.normal(0, math.sqrt(2.0 / HIDDEN), (HIDDEN, ACOUSTIC_DIM)),
        "b2": np.zeros(ACOUSTIC_DIM),
        "Wv1": rng.normal(0, math.sqrt(2.0 / ACOUSTIC_DIM), (ACOUSTIC_DIM, VOC_HIDDEN)),
        "bv1": np.zeros(VOC_HIDDEN),
        "Wv2": rng.normal(0, math.sqrt(2.0 / VOC_HIDDEN), (VOC_HIDDEN, HARMONICS + NOISE_BANDS)),
        "bv2": np.zeros(HARMONICS + NOISE_BANDS),
    }


def _forward_acoustic(w: dict[str, np.ndarray], x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    h = np.tanh(x @ w["W1"] + w["b1"])
    y = _sigmoid(h @ w["W2"] + w["b2"])
    return y, h


def _forward_vocoder(w: dict[str, np.ndarray], ac: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    hv = np.tanh(ac @ w["Wv1"] + w["bv1"])
    yv = _sigmoid(hv @ w["Wv2"] + w["bv2"])
    return yv, hv


def _adam_step(param: np.ndarray, grad: np.ndarray, m: np.ndarray, v: np.ndarray,
               t: int, lr: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    b1, b2, eps = 0.9, 0.999, 1e-8
    m = b1 * m + (1 - b1) * grad
    v = b2 * v + (1 - b2) * (grad * grad)
    mh = m / (1 - b1 ** t)
    vh = v / (1 - b2 ** t)
    param = param - lr * mh / (np.sqrt(vh) + eps)
    return param, m, v


def train_speech_model(out_dir: Optional[str | Path] = None, *, epochs: int = 260,
                       seed: int = 20261220, lr: float = 0.03, verbose: bool = False) -> dict:
    """从零训练自研声学头 + 微型声码器并保存 speech.npz / speech_meta.json。"""
    rng = np.random.default_rng(seed)
    paths = builtin_paths(out_dir)
    paths["dir"].mkdir(parents=True, exist_ok=True)
    X, Y, V = [], [], []
    n_units = 0
    for text in TRAIN_TEXTS:
        units = text_units(text)
        n_units += len(units)
        for i in range(len(units)):
            X.append(unit_features(units, i))
            y = teacher_acoustic(units, i)
            Y.append(y)
            V.append(teacher_vocoder(y))
    X = np.asarray(X, dtype=np.float64)
    Y = np.asarray(Y, dtype=np.float64)
    V = np.asarray(V, dtype=np.float64)
    w = _init_weights(rng)
    params = list(w.keys())
    m = {k: np.zeros_like(w[k]) for k in params}
    v = {k: np.zeros_like(w[k]) for k in params}
    n = len(X)
    t = 0
    loss_a = loss_v = 0.0
    for epoch in range(max(1, int(epochs))):
        # 声学头全批量梯度
        y_pred, h = _forward_acoustic(w, X)
        d2 = (y_pred - Y) * y_pred * (1.0 - y_pred) / n
        gW2 = h.T @ d2
        gb2 = d2.sum(axis=0)
        dh = (d2 @ w["W2"].T) * (1.0 - h * h)
        gW1 = X.T @ dh
        gb1 = dh.sum(axis=0)
        loss_a = float(np.mean((y_pred - Y) ** 2))
        t += 1
        w["W1"], m["W1"], v["W1"] = _adam_step(w["W1"], gW1, m["W1"], v["W1"], t, lr)
        w["b1"], m["b1"], v["b1"] = _adam_step(w["b1"], gb1, m["b1"], v["b1"], t, lr)
        w["W2"], m["W2"], v["W2"] = _adam_step(w["W2"], gW2, m["W2"], v["W2"], t, lr)
        w["b2"], m["b2"], v["b2"] = _adam_step(w["b2"], gb2, m["b2"], v["b2"], t, lr)
        # 声码器：用教师声学参数训练（推理时由声学头预测）
        yv, hv = _forward_vocoder(w, Y)
        dv = (yv - V) * yv * (1.0 - yv) / n
        gWv2 = hv.T @ dv
        gbv2 = dv.sum(axis=0)
        dhv = (dv @ w["Wv2"].T) * (1.0 - hv * hv)
        gWv1 = Y.T @ dhv
        gbv1 = dhv.sum(axis=0)
        loss_v = float(np.mean((yv - V) ** 2))
        t += 1
        w["Wv1"], m["Wv1"], v["Wv1"] = _adam_step(w["Wv1"], gWv1, m["Wv1"], v["Wv1"], t, lr)
        w["bv1"], m["bv1"], v["bv1"] = _adam_step(w["bv1"], gbv1, m["bv1"], v["bv1"], t, lr)
        w["Wv2"], m["Wv2"], v["Wv2"] = _adam_step(w["Wv2"], gWv2, m["Wv2"], v["Wv2"], t, lr)
        w["bv2"], m["bv2"], v["bv2"] = _adam_step(w["bv2"], gbv2, m["bv2"], v["bv2"], t, lr)
        if verbose and (epoch % 50 == 0 or epoch == epochs - 1):
            print(f"epoch {epoch + 1}/{epochs} acoustic_loss={loss_a:.6f} vocoder_loss={loss_v:.6f}", flush=True)
    np.savez(paths["weights"], **w)
    n_params = int(sum(int(w[k].size) for k in params))
    meta = {
        "ok": True, "version": "0.25.0-stage2", "weights": str(paths["weights"]),
        "created_at": time.strftime("%Y-%m-%d %H:%M:%S"), "seed": seed, "epochs": int(epochs),
        "samples": n, "units_in_corpus": n_units, "input_dim": INPUT_DIM, "hidden": HIDDEN,
        "acoustic_dim": ACOUSTIC_DIM, "voc_hidden": VOC_HIDDEN, "harmonics": HARMONICS,
        "noise_bands": NOISE_BANDS, "params": n_params,
        "loss_acoustic": round(loss_a, 6), "loss_vocoder": round(loss_v, 6),
        "sr": SR, "engine": "amika-self-speech-neural",
        "architecture": "Pinyin/multilingual features (32) -> Acoustic MLP -> Neural harmonic/noise vocoder -> source-filter waveform",
        "boundary": "阶段2原型：拼音/多语言音素映射 + 32维特征 + 自研声学头与微型声码器；音质为机器人原型级，非真人级。",
    }
    paths["meta"].write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return meta


class AmikaSpeech:
    """自研声学大模型声学头 + 微型声码器（阶段 2 原型，含拼音/多语言音素映射）。"""

    name = "amika-self-speech-neural"

    def __init__(self, weights_path: Optional[str | Path] = None, config: Optional[dict] = None,
                 voice: Optional[str] = None, sr: int = SR):
        self.config = config or {}
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.sr = int(sr or SR)
        self.paths = builtin_paths()
        if weights_path:
            p = Path(weights_path)
            self.paths = {"dir": p.parent, "weights": p, "meta": p.with_name(META_FILE)}
        self.weights: Optional[dict[str, np.ndarray]] = None
        self.meta: dict = {}
        self._load()

    def _load(self) -> bool:
        try:
            if not self.paths["weights"].is_file():
                return False
            with np.load(self.paths["weights"]) as z:
                need = ("W1", "b1", "W2", "b2", "Wv1", "bv1", "Wv2", "bv2")
                if not all(k in z for k in need):
                    return False
                self.weights = {k: np.asarray(z[k], dtype=np.float64) for k in need}
            mp = self.paths["meta"]
            self.meta = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else {}
            return True
        except Exception:
            self.weights = None
            return False

    def available(self, lang: str = "zh-CN") -> bool:
        del lang
        return self.weights is not None

    def available_languages(self) -> list[str]:
        return ["zh-CN", "en-US", "ja-JP", "de-DE", "es-ES", "fr-FR", "ru-RU", "ko-KR", "yue", "auto"] if self.available() else []

    def acoustic_frame(self, units: list[dict], idx: int) -> tuple[np.ndarray, np.ndarray]:
        if self.weights is None:
            raise RuntimeError("自研声学模型权重未加载")
        x = unit_features(units, idx)
        ac, _ = _forward_acoustic(self.weights, x[None, :])
        voc, _ = _forward_vocoder(self.weights, ac)
        return ac[0], voc[0]

    def render_unit(self, ac: np.ndarray, voc: np.ndarray, *,
                    rng: Optional[np.random.Generator] = None) -> np.ndarray:
        """微型神经声码器输出 → 波形片段（谐波振荡器 + 噪声带混合 + 包络）。"""
        rng = rng or np.random.default_rng(20261220)
        dur_ms = max(5.0, float(ac[6]) * 300.0)
        n = max(1, int(self.sr * dur_ms / 1000.0))
        if float(ac[11]) > 0.5 or float(ac[5]) < 0.01:
            return np.zeros(n, dtype=np.float64)
        f0s = max(60.0, float(ac[0]) * 300.0)
        f0e = max(60.0, float(ac[1]) * 300.0)
        t = np.linspace(0.0, 1.0, n, dtype=np.float64)
        f0 = f0s + (f0e - f0s) * t
        vibrato = float(ac[8])
        if vibrato > 0.01:
            f0 = f0 * (1.0 + vibrato * 0.08 * np.sin(2.0 * math.pi * 5.2 * t))
        phase_inc = 2.0 * math.pi * f0 / self.sr
        phase = np.cumsum(phase_inc)
        harm_g = np.clip(voc[:HARMONICS], 0.0, 1.0)
        # 归一化谐波能量，避免 sigmoid 缩放导致过小/削波
        hs = float(harm_g.sum())
        if hs > 1e-9:
            harm_g = harm_g / hs
        wave = np.zeros(n, dtype=np.float64)
        for k in range(1, HARMONICS + 1):
            g = float(harm_g[k - 1])
            if g > 1e-5:
                wave += g * np.sin(k * phase)
        # 噪声带：用四个简单带通近似（一阶差分/平滑噪声），按增益混合
        noise_g = np.clip(voc[HARMONICS:HARMONICS + NOISE_BANDS], 0.0, 1.0)
        if float(noise_g.sum()) > 1e-5:
            white = rng.standard_normal(n)
            n1 = np.diff(white, prepend=white[0])            # 高频
            n2 = np.convolve(n1, np.array([1.0, -0.5]), mode="same")
            bands = (n1, n2, np.convolve(white, np.ones(5) / 5.0, mode="same"), white)
            noise = np.zeros(n, dtype=np.float64)
            for g, b in zip(noise_g, bands):
                noise += float(g) * b
            noise *= 0.12
            # 辅音起音增强：前 22ms 额外噪声
            onset = np.exp(-np.arange(n) / max(1.0, self.sr * 0.018))
            wave = wave + noise * (0.55 + 0.9 * onset * (1.0 if float(ac[7]) > 0.05 else 0.25))
        # 包络：12ms 起音、22ms 收音
        env = np.ones(n, dtype=np.float64)
        a_n = min(n, int(self.sr * 0.012))
        r_n = min(n, int(self.sr * 0.022))
        if a_n > 0:
            env[:a_n] = np.linspace(0.0, 1.0, a_n)
        if r_n > 0:
            env[-r_n:] *= np.linspace(1.0, 0.0, r_n)
        amp = float(np.clip(ac[5], 0.0, 1.0)) * 0.55
        return wave * env * amp

    def synthesize_samples(self, text: str, lang: str = "zh-CN", *,
                           voice: Optional[str] = None) -> np.ndarray:
        if self.weights is None:
            raise RuntimeError("自研声学模型权重未加载，请先训练：python scripts/train_amika_speech.py")
        units = text_units(text, lang)
        if not units:
            return np.zeros(int(self.sr * 0.1), dtype=np.float64)
        rng = np.random.default_rng(20261220)
        parts: list[np.ndarray] = []
        for i in range(len(units)):
            ac, voc = self.acoustic_frame(units, i)
            parts.append(self.render_unit(ac, voc, rng=rng))
        samples = np.concatenate(parts) if parts else np.zeros(1)
        peak = float(np.max(np.abs(samples))) if samples.size else 0.0
        if peak > 0.9:
            samples = samples * (0.9 / peak)
        vb_voice = self.voicebank_voice if voice is None else str(voice or "").strip()
        if vb_voice:
            # 交给 VoiceBank 做完整 DSP；这里只写临时 WAV 再读回，避免重复实现
            tmp = Path(os.environ.get("TEMP") or "/tmp") / f"amika_speech_vb_{os.getpid()}.wav"
            _write_wav(tmp, samples.tolist(), self.sr)
            try:
                from .. import voicebank as _vb
                _vb.apply_wav_inplace(tmp, vb_voice, config=self.config or None)
                from ..voicebank import _read_wav
                samples = np.asarray(_read_wav(tmp)[0], dtype=np.float64)
            except Exception:
                pass
            finally:
                try:
                    tmp.unlink()
                except Exception:
                    pass
        return samples

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   voice: Optional[str] = None) -> Path:
        samples = self.synthesize_samples(text, lang, voice=voice)
        if out_wav is None:
            base = Path(os.environ.get("TEMP") or "/tmp") / "amika_speech"
            base.mkdir(parents=True, exist_ok=True)
            out_wav = base / f"speech_{time.strftime('%Y%m%d_%H%M%S')}_{os.getpid()}.wav"
        return _write_wav(Path(out_wav), samples.tolist(), self.sr)


class SelfSpeechTts:
    """与 PiperTts / WindowsNativeTts 接口兼容的自研声学模型 TTS 包装。"""

    name = "amika-self-speech-neural"

    def __init__(self, *, voice: Optional[str] = None, config: Optional[dict] = None,
                 cache_dir: Optional[str | Path] = None, weights_path: Optional[str | Path] = None):
        self.voicebank_voice = str(voice).strip() if voice else ""
        self.config = config or {}
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.model = AmikaSpeech(weights_path=weights_path, config=self.config, voice=voice)

    def available(self, lang: str = "zh-CN") -> bool:
        return self.model.available(lang)

    def available_languages(self) -> list[str]:
        return self.model.available_languages()

    def synthesize(self, text: str, lang: str = "zh-CN", out_wav: Optional[str | Path] = None, *,
                   voice: Optional[str] = None, **_kw) -> Path:
        t = str(text or "").strip()
        if not t:
            raise ValueError("要合成的文本为空")
        if out_wav is None and self.cache_dir is not None:
            self.cache_dir.mkdir(parents=True, exist_ok=True)
            key = hashlib.sha256(f"speech|{lang}|{t}|{voice or self.voicebank_voice}".encode("utf-8")).hexdigest()[:20]
            out_wav = self.cache_dir / f"speech_{key}.wav"
        return self.model.synthesize(t, lang, out_wav=out_wav, voice=voice)

    def speak(self, text: str, lang: str = "zh-CN", *, voice: Optional[str] = None) -> Path:
        path = self.synthesize(text, lang, voice=voice)
        try:
            if sys.platform.startswith("win"):
                selfwin.play_sound(path, async_=False)
            else:
                import subprocess
                for cmd in (["aplay", "-q", str(path)], ["paplay", str(path)]):
                    try:
                        subprocess.run(cmd, check=False, timeout=120)
                        break
                    except FileNotFoundError:
                        continue
        except Exception:
            pass
        return path


def speech_status(weights_path: Optional[str | Path] = None) -> dict:
    model = AmikaSpeech(weights_path=weights_path)
    meta = dict(model.meta or {})
    return {
        "ok": model.available(), "engine": model.name,
        "weights": str(model.paths["weights"]), "weights_present": model.paths["weights"].is_file(),
        "params": meta.get("params"), "epochs": meta.get("epochs"),
        "loss_acoustic": meta.get("loss_acoustic"), "loss_vocoder": meta.get("loss_vocoder"),
        "architecture": meta.get("architecture"),
        "boundary": meta.get("boundary") or "阶段1原型：自研声学头+微型声码器，直接出声，但非真人级。",
    }


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description="Amika 自研声学模型训练/状态/合成")
    ap.add_argument("action", choices=["train", "status", "say"], nargs="?", default="status")
    ap.add_argument("--out-dir", default=None)
    ap.add_argument("--epochs", type=int, default=260)
    ap.add_argument("--text", default="你好，这是 Amika 自研声学模型。")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()
    if args.action == "train":
        print(json.dumps(train_speech_model(args.out_dir, epochs=args.epochs, verbose=True), ensure_ascii=False, indent=2))
    elif args.action == "say":
        m = AmikaSpeech()
        p = m.synthesize(args.text, out_wav=args.out)
        print(json.dumps({"ok": True, "audio": str(p), "bytes": Path(p).stat().st_size}, ensure_ascii=False))
    else:
        print(json.dumps(speech_status(), ensure_ascii=False, indent=2))
