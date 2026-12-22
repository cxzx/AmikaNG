"""Amika 自研替代套件（0.29.0）：纯标准库/NumPy 的 OCR 与唤醒词模块。

* SelfOcr：5×7 自研点阵字形模板 + Otsu 二值化 + 投影切字 + Hamming 模板匹配，
  替代 Tesseract 的基础 ASCII/数字识别（不伪造中文识别结果）；
* WakeWordDetector：自研 8 带对数能量特征 + CMVN + DTW 模板匹配，替代外部
  唤醒词 SDK（需要在本地录制/提供模板 WAV）。

边界：SelfOcr 针对规则印刷体拉丁字母/数字，复杂字体、手写、中文需模板扩展或保留可选
外部 OCR；WakeWordDetector 是模板匹配，不是大规模神经网络唤醒引擎，噪声环境需更多模板。
"""
from __future__ import annotations

import math
import struct
import wave
from pathlib import Path
from typing import Iterable, Optional

NATIVE_VERSION = "0.29.0-selfnative"

# 5x7 点阵（每行 5 个字符，# 为前景）
_GLYPHS: dict[str, list[str]] = {
    "0": [".###.", "#...#", "#..##", "#.#.#", "##..#", "#...#", ".###."],
    "1": ["..#..", ".##..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "2": [".###.", "#...#", "....#", "...#.", "..#..", ".#...", "#####"],
    "3": ["#####", "...#.", "..#..", "...#.", "....#", "#...#", ".###."],
    "4": ["...#.", "..##.", ".#.#.", "#..#.", "#####", "...#.", "...#."],
    "5": ["#####", "#....", "####.", "....#", "....#", "#...#", ".###."],
    "6": ["..##.", ".#...", "#....", "####.", "#...#", "#...#", ".###."],
    "7": ["#####", "....#", "...#.", "..#..", ".#...", ".#...", ".#..."],
    "8": [".###.", "#...#", "#...#", ".###.", "#...#", "#...#", ".###."],
    "9": [".###.", "#...#", "#...#", ".####", "....#", "...#.", ".##.."],
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "B": ["####.", "#...#", "#...#", "####.", "#...#", "#...#", "####."],
    "C": [".###.", "#...#", "#....", "#....", "#....", "#...#", ".###."],
    "D": ["####.", "#...#", "#...#", "#...#", "#...#", "#...#", "####."],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "F": ["#####", "#....", "#....", "####.", "#....", "#....", "#...."],
    "G": [".###.", "#...#", "#....", "#.###", "#...#", "#...#", ".###."],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": [".###.", "..#..", "..#..", "..#..", "..#..", "..#..", ".###."],
    "J": ["..###", "...#.", "...#.", "...#.", "...#.", "#..#.", ".##.."],
    "K": ["#...#", "#..#.", "#.#..", "##...", "#.#..", "#..#.", "#...#"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "Q": [".###.", "#...#", "#...#", "#...#", "#.#.#", "#..#.", ".##.#"],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "U": ["#...#", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "W": ["#...#", "#...#", "#...#", "#.#.#", "#.#.#", "##.##", "#...#"],
    "X": ["#...#", "#...#", ".#.#.", "..#..", ".#.#.", "#...#", "#...#"],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "Z": ["#####", "....#", "...#.", "..#..", ".#...", "#....", "#####"],
}
_TEMPLATES: dict[str, tuple[float, ...]] = {
    k: tuple(1.0 if (r[c] == "#") else 0.0 for r in rows for c in range(5))
    for k, rows in _GLYPHS.items()
}


class SelfOcr:
    """自研基础 OCR：规则印刷体 0-9/A-Z 识别；输出为空时如实返回空文本。"""

    name = "amika-self-ocr-bitmap"

    def __init__(self, *, min_confidence: float = 0.55):
        self.min_confidence = float(min_confidence)

    @staticmethod
    def _otsu(gray: list[int]) -> int:
        hist = [0] * 256
        for v in gray:
            hist[v] += 1
        total = len(gray)
        sum_all = sum(i * h for i, h in enumerate(hist))
        sum_b = 0.0
        w_b = 0
        best_t, best_var = 127, -1.0
        for t in range(256):
            w_b += hist[t]
            if w_b == 0:
                continue
            w_f = total - w_b
            if w_f == 0:
                break
            sum_b += t * hist[t]
            m_b = sum_b / w_b
            m_f = (sum_all - sum_b) / w_f
            var = w_b * w_f * (m_b - m_f) ** 2
            if var > best_var:
                best_var, best_t = var, t
        return best_t

    def _to_bits(self, img, max_side: int = 640) -> Optional[tuple[int, int, list[list[int]]]]:
        w, h = int(img.width), int(img.height)
        if w <= 0 or h <= 0:
            return None
        rgb = img.rgb
        # 下采样（仅当过大时）
        scale = min(1.0, float(max_side) / max(w, h))
        nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
        gray: list[int] = []
        for y in range(nh):
            sy = min(h - 1, int(y / scale))
            row = sy * w * 3
            for x in range(nw):
                sx = min(w - 1, int(x / scale))
                i = row + sx * 3
                r, g, b = rgb[i], rgb[i + 1], rgb[i + 2]
                gray.append((r * 299 + g * 587 + b * 114) // 1000)
        lo, hi = min(gray), max(gray)
        if hi - lo < 40:
            return nw, nh, []
        t = self._otsu(gray)
        # 双峰直方图下 Otsu 可能停在端点，取中间值；前景按“少数色”判定（文字通常少于背景）
        if t <= lo or t >= hi:
            t = (lo + hi) // 2
        count_dark = sum(1 for v in gray if v < t)
        dark_fg = count_dark <= len(gray) / 2
        bits: list[list[int]] = []
        for y in range(nh):
            row = gray[y * nw:(y + 1) * nw]
            bits.append([1 if ((v < t) if dark_fg else (v >= t)) else 0 for v in row])
        return nw, nh, bits

    @staticmethod
    def _bbox(bits: list[list[int]], x0: int, y0: int, x1: int, y1: int) -> list[float]:
        # 采样到 5x7 网格（面积平均）
        out: list[float] = []
        bw, bh = max(1, x1 - x0), max(1, y1 - y0)
        for gy in range(7):
            for gx in range(5):
                sx0 = x0 + gx * bw // 5
                sx1 = max(sx0 + 1, x0 + (gx + 1) * bw // 5)
                sy0 = y0 + gy * bh // 7
                sy1 = max(sy0 + 1, y0 + (gy + 1) * bh // 7)
                s = 0
                n = 0
                for yy in range(sy0, min(sy1, len(bits))):
                    for xx in range(sx0, min(sx1, len(bits[yy]))):
                        s += bits[yy][xx]
                        n += 1
                out.append(s / max(1, n))
        return out

    def _match(self, grid: list[float]) -> tuple[str, float]:
        best_ch, best_d = "", 1e9
        for ch, tpl in _TEMPLATES.items():
            d = sum((a - b) ** 2 for a, b in zip(grid, tpl))
            if d < best_d:
                best_d, best_ch = d, ch
        conf = max(0.0, 1.0 - best_d / 35.0)
        return best_ch, conf

    def recognize(self, image, *, max_side: int = 640) -> dict:
        """识别 DecodedImage（vision_engine.DecodedImage）里的规则印刷体。"""
        got = self._to_bits(image, max_side=max_side)
        if got is None:
            return {"ok": False, "engine": self.name, "text": "", "confidence": 0.0, "error": "空图"}
        nw, nh, bits = got
        if not bits:
            return {"ok": True, "engine": self.name, "text": "", "confidence": 0.0, "chars": 0}
        rows = [y for y in range(nh) if any(bits[y])]
        if not rows:
            return {"ok": True, "engine": self.name, "text": "", "confidence": 0.0, "chars": 0}
        # 行带分割
        bands: list[tuple[int, int]] = []
        start = prev = rows[0]
        for y in rows[1:]:
            if y - prev > 2:
                bands.append((start, prev + 1))
                start = y
            prev = y
        bands.append((start, prev + 1))
        lines: list[str] = []
        confs: list[float] = []
        for y0, y1 in bands:
            col_has = [any(bits[y][x] for y in range(y0, y1)) for x in range(nw)]
            xs = [x for x, v in enumerate(col_has) if v]
            if not xs:
                continue
            glyphs: list[tuple[int, int]] = []
            gs = gp = xs[0]
            for x in xs[1:]:
                if x - gp > 2:
                    glyphs.append((gs, gp + 1))
                    gs = x
                gp = x
            glyphs.append((gs, gp + 1))
            chars: list[str] = []
            for x0, x1 in glyphs:
                if x1 - x0 < 2:
                    continue
                grid = self._bbox(bits, x0, y0, x1, y1)
                ch, conf = self._match(grid)
                if conf >= self.min_confidence:
                    chars.append(ch)
                    confs.append(conf)
                else:
                    chars.append("?")
                    confs.append(conf)
            if chars:
                lines.append("".join(chars))
        text = "\n".join(lines)
        ok_ratio = (sum(1 for c in text if c != "?") / max(1, len(text.replace("\n", ""))))
        return {"ok": True, "engine": self.name, "text": text,
                "lines": len(lines), "chars": len(text.replace("\n", "")),
                "confidence": round((sum(confs) / len(confs)) if confs else 0.0, 4),
                "recognized_ratio": round(ok_ratio, 4)}


# --------------------------------------------------------------------------- 自研唤醒词
def _read_wav_mono(path: str | Path) -> tuple[list[float], int]:
    with wave.open(str(path), "rb") as wf:
        ch, sw, sr, n = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        raw = wf.readframes(n)
    if sw == 2:
        vals = struct.unpack("<" + "h" * (len(raw) // 2), raw)
        scale = 32768.0
    elif sw == 1:
        vals = struct.unpack("<" + "B" * len(raw), raw)
        scale = 128.0
    elif sw == 4:
        vals = struct.unpack("<" + "i" * (len(raw) // 4), raw)
        scale = 2147483648.0
    else:
        raise ValueError(f"不支持的 WAV 位深：{sw}")
    if ch > 1:
        vals = vals[::ch]
    return [float(v) / scale for v in vals], sr


def _goertzel(samples: list[float], sr: int, freq: float) -> float:
    n = len(samples)
    if n == 0:
        return 0.0
    w = 2.0 * math.pi * freq / sr
    coeff = 2.0 * math.cos(w)
    s0 = s1 = s2 = 0.0
    for x in samples:
        s0 = x + coeff * s1 - s2
        s2, s1 = s1, s0
    power = s1 * s1 + s2 * s2 - coeff * s1 * s2
    return max(0.0, power) / (n * n)


class WakeWordDetector:
    """自研 8 带能量特征 + CMVN + DTW 的轻量唤醒词/模板匹配器。"""

    name = "amika-self-wakeword-dtw"
    BANDS = (200, 350, 550, 800, 1100, 1500, 2100, 2900)

    def __init__(self, template_dir: str | Path, *, threshold: float = 0.22):
        self.dir = Path(template_dir)
        self.threshold = float(threshold)
        self.templates: dict[str, list[list[list[float]]]] = {}
        self.reload()

    @classmethod
    def features(cls, samples: Iterable[float], sr: int = 16000) -> list[list[float]]:
        x = list(samples)
        if not x:
            return []
        win = max(8, int(sr * 0.025))
        hop = max(1, int(sr * 0.010))
        feats: list[list[float]] = []
        for i in range(0, max(1, len(x) - win + 1), hop):
            fr = x[i:i + win]
            if not fr:
                break
            e = sum(v * v for v in fr) / len(fr)
            if e < 1e-7:
                continue
            row = [math.log10(e + 1e-9)]
            row += [math.log10(_goertzel(fr, sr, f) + 1e-12) for f in cls.BANDS]
            feats.append(row)
        if not feats:
            return []
        dim = len(feats[0])
        for d in range(dim):
            vals = [r[d] for r in feats]
            mu = sum(vals) / len(vals)
            sd = math.sqrt(sum((v - mu) ** 2 for v in vals) / len(vals)) + 1e-6
            for r in feats:
                r[d] = (r[d] - mu) / sd
        return feats

    @staticmethod
    def _dist(a: list[float], b: list[float]) -> float:
        return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / max(1, len(a)))

    def _dtw(self, a: list[list[float]], b: list[list[float]]) -> float:
        if not a or not b:
            return 1e9
        n, m = len(a), len(b)
        INF = 1e9
        prev = [INF] * (m + 1)
        prev[0] = 0.0
        for i in range(1, n + 1):
            cur = [INF] * (m + 1)
            for j in range(1, m + 1):
                cur[j] = self._dist(a[i - 1], b[j - 1]) + min(prev[j], cur[j - 1], prev[j - 1])
            prev = cur
        return prev[m] / (n + m)

    def reload(self) -> None:
        self.templates = {}
        if not self.dir.is_dir():
            return
        for f in sorted(self.dir.glob("*.npz")):
            try:
                import numpy as np
                z = np.load(f)
                self.templates[f.stem] = [z[k].tolist() for k in z.files]
            except Exception:
                continue

    def enroll_samples(self, name: str, samples: Iterable[float], sr: int = 16000) -> dict:
        feats = self.features(samples, sr)
        if not feats:
            raise ValueError("模板音频为空或能量过低")
        self.dir.mkdir(parents=True, exist_ok=True)
        import numpy as np
        idx = 1
        while (self.dir / f"{name}_{idx}.npz").exists():
            idx += 1
        out = self.dir / f"{name}_{idx}.npz"
        np.savez(out, template=np.asarray(feats, dtype="float32"))
        self.reload()
        return {"ok": True, "template": str(out), "name": name, "frames": len(feats)}

    def enroll_file(self, name: str, wav_path: str | Path) -> dict:
        samples, sr = _read_wav_mono(wav_path)
        return self.enroll_samples(name, samples, sr)

    def match(self, samples: Iterable[float], sr: int = 16000) -> dict:
        if not self.templates:
            return {"ok": False, "matched": False, "engine": self.name, "error": "没有唤醒词模板"}
        feats = self.features(samples, sr)
        if not feats:
            return {"ok": True, "matched": False, "engine": self.name, "score": 1e9, "reason": "静音"}
        best_name, best = "", 1e9
        for name, tpls in self.templates.items():
            for tpl in tpls:
                d = self._dtw(feats, tpl)
                if d < best:
                    best, best_name = d, name
        return {"ok": True, "matched": bool(best <= self.threshold), "engine": self.name,
                "score": round(float(best), 4), "threshold": self.threshold, "name": best_name}

    def match_file(self, wav_path: str | Path) -> dict:
        samples, sr = _read_wav_mono(wav_path)
        return self.match(samples, sr)


def status(template_dir: Optional[str | Path] = None) -> dict:
    out = {"ok": True, "version": NATIVE_VERSION,
           "ocr": {"engine": SelfOcr.name, "format": "5x7 bitmap", "charset": "0-9 A-Z",
                   "external_dependencies": []},
           "wakeword": {"engine": WakeWordDetector.name, "method": "8-band log-energy + CMVN + DTW",
                        "external_dependencies": []}}
    if template_dir:
        try:
            det = WakeWordDetector(template_dir)
            out["wakeword"]["templates"] = len(det.templates)
            out["wakeword"]["dir"] = str(det.dir)
        except Exception as exc:
            out["wakeword"]["error"] = f"{type(exc).__name__}: {exc}"
    return out