"""青龙神经元级 11 类模态真实公开数据门禁（Colab Pro T4 / PyTorch）。

在真实公开多模态数据（非合成）上，对 V4 的 11 类模态分别做：
  连续 MLP 教师训练 → 脉冲 LIF 学生直接训练 / 教师软标签蒸馏训练；
  对比测试准确率、脉冲发放率与能耗代理。

诚实边界：
- 这是小规模真实数据门禁（每类最多 120 训练 / 50 测试，64 维手工特征），
  用于验证神经元级分支能接入 11 类真实模态并保持稀疏脉冲；
- 不是完整 V4/80M Transformer 的替代训练，也不宣称生物神经元级智能；
- 公开数据集只用于读取真实数据，不复制第三方源码。
"""
from __future__ import annotations

import argparse
import io
import json
import os
import random
import sys
import tarfile
import time
import urllib.request
import zipfile
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

MODALITIES = [
    "text", "image", "audio", "video", "event", "depth",
    "thermal", "imu", "tactile", "env", "physio",
]
DATA_DIR = Path(os.environ.get("AMIKA_NEURON_DATA", "/content/amika_neuron_data"))
SEED = 20261231
# LIF sparsity tuning for real-data gate: raise threshold to keep firing rate <= 0.60.
LIF_THRESHOLD = 0.80
LIF_DECAY = 0.85
KD_ALPHA = 0.10
KD_TEMP = 2.0
FIRING_TARGET = 0.30
FIRING_BETA = 4.0
# Per-modality training budgets (difficulty/sample-size based; rows record their own budget).
MODALITY_BUDGET = {
    "image": (150, 160, 16),
    "video": (250, 192, 16),
    "physio": (250, 192, 16),
}


def log(msg: str) -> None:
    print(f"[neuron-real] {msg}", flush=True)


def _balanced_split(X, y, max_train=120, max_test=50, seed=SEED):
    """按类别分层抽样并切分；返回 (Xtr, ytr, Xte, yte, class_names)。"""
    X = np.asarray(X, dtype=np.float32)
    y = np.asarray(y, dtype=np.int64)
    rng = np.random.default_rng(seed)
    classes = sorted(set(int(v) for v in y))
    Xtr, ytr, Xte, yte = [], [], [], []
    for c in classes:
        idx = np.where(y == c)[0].copy()
        rng.shuffle(idx)
        n_train = min(max_train, max(1, min(len(idx) - 1, int(round(len(idx) * 0.72)))))
        n_test = min(max_test, len(idx) - n_train)
        if n_test < 1:
            n_test = 1
            n_train = max(1, len(idx) - 1)
        Xtr.append(X[idx[:n_train]])
        ytr.append(np.full(n_train, c, dtype=np.int64))
        Xte.append(X[idx[n_train:n_train + n_test]])
        yte.append(np.full(n_test, c, dtype=np.int64))
    Xtr = np.vstack(Xtr).astype(np.float32)
    Xte = np.vstack(Xte).astype(np.float32)
    ytr = np.concatenate(ytr)
    yte = np.concatenate(yte)
    remap = {c: i for i, c in enumerate(classes)}
    ytr = np.array([remap[int(v)] for v in ytr], dtype=np.int64)
    yte = np.array([remap[int(v)] for v in yte], dtype=np.int64)
    return Xtr, ytr, Xte, yte, [str(c) for c in classes]


def _resize_gray(img, size: int = 8) -> np.ndarray:
    from PIL import Image
    if not isinstance(img, Image.Image):
        img = Image.fromarray(np.asarray(img))
    g = img.convert("L").resize((size, size), Image.BILINEAR)
    return (np.asarray(g, dtype=np.float32) / 255.0).reshape(-1)


def _rgb_gray_feature(img, size: int = 4) -> np.ndarray:
    """RGB 4x4 (48) + 灰度 4x4 (16) = 64 维。"""
    from PIL import Image
    if not isinstance(img, Image.Image):
        img = Image.fromarray(np.asarray(img))
    rgb = img.convert("RGB").resize((size, size), Image.BILINEAR)
    arr = np.asarray(rgb, dtype=np.float32) / 255.0
    gray = np.asarray(rgb.convert("L").resize((size, size), Image.BILINEAR), dtype=np.float32) / 255.0
    return np.concatenate([arr.reshape(-1), gray.reshape(-1)]).astype(np.float32)


def _download(url: str, dst: Path, timeout: int = 90) -> Path:
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size > 0:
        return dst
    log(f"download {dst.name} <- {url[:100]}")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r, open(dst, "wb") as f:
        while True:
            chunk = r.read(1024 * 1024)
            if not chunk:
                break
            f.write(chunk)
    return dst


def _raw_hf(path: str, name: str) -> Path:
    return _download("https://huggingface.co/" + path, DATA_DIR / name)


def _unzip(path: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        z.extractall(out)


# ----------------------------- loaders -----------------------------

def load_text():
    from datasets import load_dataset
    ds = None
    for name in ("ag_news", "fancyzhx/ag_news"):
        try:
            ds = load_dataset(name, split="train")
            break
        except Exception as exc:
            log(f"text {name} failed: {exc}")
    if ds is None:
        raise RuntimeError("ag_news unavailable")
    texts, labels, counts = [], [], Counter()
    for row in ds:
        y = int(row["label"])
        if 0 <= y < 4 and counts[y] < 600:
            texts.append(str(row["text"]))
            labels.append(y)
            counts[y] += 1
        if all(counts[c] >= 600 for c in range(4)):
            break
    from sklearn.feature_extraction.text import TfidfVectorizer
    idx = np.arange(len(texts))
    rng = np.random.default_rng(SEED)
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    tr_idx, te_idx = idx[:n_train], idx[n_train:]
    vec = TfidfVectorizer(max_features=64, stop_words="english")
    Xtr = vec.fit_transform([texts[i] for i in tr_idx]).toarray()
    Xte = vec.transform([texts[i] for i in te_idx]).toarray()
    tr = _balanced_split(Xtr, [labels[i] for i in tr_idx])
    te = _balanced_split(Xte, [labels[i] for i in te_idx])
    return tr[0], tr[1], te[0], te[1], tr[4]


def load_image():
    from torchvision import datasets
    root = DATA_DIR / "cifar10"
    tr_ds = datasets.CIFAR10(root=str(root), train=True, download=True)
    te_ds = datasets.CIFAR10(root=str(root), train=False, download=True)
    classes = [0, 1, 2, 3]
    names = ["airplane", "automobile", "bird", "cat"]
    def collect(ds, cap):
        buckets = {c: [] for c in classes}
        for img, lab in zip(ds.data, ds.targets):
            lab = int(lab)
            if lab in buckets and len(buckets[lab]) < cap:
                buckets[lab].append(_resize_gray(img, 8))
        return buckets
    tr_b = collect(tr_ds, 300)
    te_b = collect(te_ds, 300)
    # Official train/test split + horizontal-flip augmentation on train only (no leakage).
    Xtr, ytr, Xte, yte = [], [], [], []
    for ci, c in enumerate(classes):
        arr = np.asarray(tr_b[c][:150], np.float32)
        flips = arr.reshape(-1, 8, 8)[:, :, ::-1].reshape(-1, 64)
        Xtr.extend([arr, flips])
        ytr.extend([np.full(len(arr), ci, np.int64), np.full(len(flips), ci, np.int64)])
        arrt = np.asarray(te_b[c][:100], np.float32)
        Xte.append(arrt); yte.append(np.full(len(arrt), ci, np.int64))
    return (np.vstack(Xtr).astype(np.float32), np.concatenate(ytr),
            np.vstack(Xte).astype(np.float32), np.concatenate(yte), names)


def _audio_feature(arr: np.ndarray, sr: int) -> np.ndarray:
    a = np.asarray(arr, dtype=np.float32).reshape(-1)
    if a.size == 0:
        return np.zeros(64, np.float32)
    a = a / (np.max(np.abs(a)) + 1e-6)
    n_fft, hop = 1024, 512
    if a.size < n_fft:
        a = np.pad(a, (0, n_fft - a.size))
    frames = []
    for start in range(0, a.size - n_fft + 1, hop):
        frames.append(np.abs(np.fft.rfft(a[start:start + n_fft] * np.hanning(n_fft))))
    S = np.asarray(frames, np.float32)  # (F, 513)
    S = np.log1p(S)
    # 16 log-spaced bands (start from bin 1: geomspace cannot include zero)
    edges = np.unique(np.round(np.geomspace(1, S.shape[1] - 1, 16)).astype(int))
    edges = np.concatenate([[0], edges])
    if len(edges) < 17:
        edges = np.linspace(0, S.shape[1] - 1, 17).astype(int)
    bands = np.stack([S[:, edges[i]:max(edges[i] + 1, edges[i + 1])].mean(axis=1)
                      for i in range(16)], axis=1)  # (F,16)
    T = bands.shape[0]
    chunks = np.array_split(bands, 4, axis=0)
    feat = np.stack([c.mean(axis=0) if len(c) else np.zeros(16) for c in chunks], axis=0)
    return feat.reshape(-1).astype(np.float32)


def load_audio():
    from datasets import load_dataset
    ds = load_dataset("ashraq/esc50", split="train")
    # four acoustically distinct ESC-50 classes: dog / rain / crying_baby / helicopter
    targets = [0, 10, 20, 40]
    names = ["dog", "rain", "crying_baby", "helicopter"]
    target_to_lab = {t: i for i, t in enumerate(targets)}
    X, y, counts = [], [], Counter()
    for row in ds:
        t = int(row["target"])
        if t not in target_to_lab:
            continue
        lab = target_to_lab[t]
        if counts[lab] < 40:
            a = row["audio"]
            arr = np.asarray(a["array"], dtype=np.float32)
            X.append(_audio_feature(arr, int(a.get("sampling_rate", 44100))))
            y.append(lab)
            counts[lab] += 1
        if all(counts[c] >= 40 for c in range(4)):
            break
    if len(set(y)) < 4:
        raise RuntimeError(f"audio classes <4: {Counter(y)}")
    # rows are ordered; split before balanced split to avoid leakage across same order
    idx = np.arange(len(X))
    rng = np.random.default_rng(SEED)
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    X = np.asarray(X, np.float32); y = np.asarray(y, np.int64)
    tr = _balanced_split(X[idx[:n_train]], y[idx[:n_train]])
    te = _balanced_split(X[idx[n_train:]], y[idx[n_train:]])
    return tr[0], tr[1], te[0], te[1], names


def _video_features(path: Path, n_clips: int = 3, frames_per_clip: int = 8) -> list:
    """Return up to 3 temporal-clip 64-d features from one video (4x4 gray mean/std/max/diff)."""
    import cv2
    cap = cv2.VideoCapture(str(path))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    sample_n = max(frames_per_clip, n_clips * frames_per_clip)
    picks = np.linspace(0, max(0, total - 1), sample_n).astype(int) if total > 0 else list(range(sample_n))
    sampled = []
    for p in picks:
        if total > 0:
            cap.set(cv2.CAP_PROP_POS_FRAMES, int(p))
        ok, frame = cap.read()
        if not ok:
            continue
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        sampled.append(cv2.resize(g, (4, 4), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0)
    cap.release()
    if not sampled:
        return [np.zeros(64, np.float32)]
    sampled = np.asarray(sampled, np.float32)  # (N,4,4)
    n = len(sampled)
    feats = []
    for c in range(n_clips):
        start = int(round(c * max(0, n - frames_per_clip) / max(1, n_clips - 1))) if n > frames_per_clip else 0
        clip = sampled[start:start + frames_per_clip]
        if len(clip) < 2:
            continue
        mean = clip.mean(axis=0); std = clip.std(axis=0); mx = clip.max(axis=0)
        diff = np.abs(np.diff(clip, axis=0)).mean(axis=0) if len(clip) > 1 else np.zeros_like(mean)
        feats.append(np.concatenate([mean.reshape(-1), std.reshape(-1), mx.reshape(-1), diff.reshape(-1)]).astype(np.float32))
    return feats if feats else [np.zeros(64, np.float32)]


def load_video():
    import cv2  # noqa: F401
    from huggingface_hub import hf_hub_download
    tar_path = Path(hf_hub_download("sayakpaul/ucf101-subset", "UCF101_subset.tar.gz",
                                    repo_type="dataset", local_dir=str(DATA_DIR / "hf_ucf")))
    out = DATA_DIR / "ucf101_subset"
    have = list(out.rglob("*.avi")) + list(out.rglob("*.mp4")) if out.exists() else []
    if not have:
        out.mkdir(parents=True, exist_ok=True)
        log("extract ucf101_subset")
        with tarfile.open(tar_path, "r:*") as tf:
            tf.extractall(out)
    files = list(out.rglob("*.avi")) + list(out.rglob("*.mp4"))
    by_cls = {}
    for f in files:
        by_cls.setdefault(f.parent.name, []).append(f)
    classes = sorted([c for c, v in by_cls.items() if len(v) >= 4], key=lambda c: -len(by_cls[c]))[:4]
    if len(classes) < 4:
        classes = sorted(by_cls.keys())[:4]
    # Split by video first, then extract 3 temporal clips per video: no clip leakage across splits.
    Xtr, ytr, Xte, yte = [], [], [], []
    rng = np.random.default_rng(SEED)
    for ci, c in enumerate(classes):
        vids = sorted(by_cls[c])[:80]
        order = rng.permutation(len(vids))
        n_tr = max(1, min(len(vids) - 1, int(round(len(vids) * 0.72))))
        for j in order[:n_tr]:
            for f in _video_features(vids[j]):
                Xtr.append(f); ytr.append(ci)
        for j in order[n_tr:]:
            for f in _video_features(vids[j]):
                Xte.append(f); yte.append(ci)
    tr = _balanced_split(np.asarray(Xtr, np.float32), np.asarray(ytr, np.int64), max_train=120, max_test=50)
    te = _balanced_split(np.asarray(Xte, np.float32), np.asarray(yte, np.int64), max_train=120, max_test=50)
    return tr[0], tr[1], te[0], te[1], classes


def _parse_nmnist(raw: bytes) -> np.ndarray:
    a = np.frombuffer(raw, dtype=np.uint8).astype(np.uint32)
    n = len(a) // 5
    if n == 0:
        return np.zeros((0, 4), np.int64)
    a = a[:n * 5].reshape(n, 5)
    x = a[:, 0].astype(np.int64)
    y = a[:, 1].astype(np.int64)
    p = ((a[:, 2] & 128) >> 7).astype(np.int64)
    t = ((a[:, 2] & 127) << 16) | (a[:, 3] << 8) | a[:, 4]
    # overflow events
    ov = np.where(y == 240)[0]
    for oi in ov:
        t[oi:] += 2 ** 13
    keep = y != 240
    return np.stack([x[keep], y[keep], t[keep], p[keep]], axis=1)


def _event_feature(events: np.ndarray) -> np.ndarray:
    feat = np.zeros((4, 4, 4), np.float32)  # time bins x y x x (4x4)
    if events.size == 0:
        return feat.reshape(-1)
    t = events[:, 2].astype(np.float64)
    tmin, tmax = float(t.min()), float(t.max())
    tb = np.clip(((t - tmin) / max(tmax - tmin, 1e-6) * 4).astype(int), 0, 3)
    x = np.clip(events[:, 0] * 4 // 34, 0, 3)
    y = np.clip(events[:, 1] * 4 // 34, 0, 3)
    pol = events[:, 3]
    for k in range(len(events)):
        feat[tb[k], y[k], x[k]] += 1.0 if pol[k] else -1.0
    feat = np.sign(feat) * np.log1p(np.abs(feat))
    return feat.reshape(-1).astype(np.float32)


def load_event():
    from huggingface_hub import HfApi, hf_hub_download
    api = HfApi()
    out = DATA_DIR / "nmnist"
    out.mkdir(parents=True, exist_ok=True)
    classes = [0, 1, 2, 3]
    X, y = [], []
    for c in classes:
        try:
            entries = list(api.list_repo_tree("Blackrose900/N-MNIST", path_in_repo=f"Train/{c}",
                                              repo_type="dataset", recursive=False))
        except Exception as exc:
            log(f"event list {c} failed: {exc}")
            continue
        files = [e.path for e in entries if getattr(e, "path", "").endswith(".bin")][:60]
        for path in files:
            local = hf_hub_download("Blackrose900/N-MNIST", path, repo_type="dataset", local_dir=str(out))
            ev = _parse_nmnist(Path(local).read_bytes())
            X.append(_event_feature(ev))
            y.append(c)
        log(f"event class {c}: {len(files)} files")
    if len(set(y)) < 4:
        raise RuntimeError(f"event classes <4: {Counter(y)}")
    X, y = np.asarray(X, np.float32), np.asarray(y, np.int64)
    idx = np.arange(len(X))
    rng = np.random.default_rng(SEED)
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    tr = _balanced_split(X[idx[:n_train]], y[idx[:n_train]], max_train=60, max_test=40)
    te = _balanced_split(X[idx[n_train:]], y[idx[n_train:]], max_train=60, max_test=40)
    return tr[0], tr[1], te[0], te[1], [str(c) for c in classes]


def load_depth():
    from datasets import load_dataset
    ds = load_dataset("wyrx/NYUDepthv2_seg", split="train")
    rows = []
    counts = Counter()
    for row in ds:
        label = np.asarray(row["label"])
        if label.ndim == 3:
            # palette image -> take first channel index (PIL P)
            lab = label[..., 0]
        else:
            lab = label
        vals, cnts = np.unique(lab.reshape(-1), return_counts=True)
        # exclude black/background 0 when possible
        order = np.argsort(-cnts)
        dom = None
        for oi in order:
            if int(vals[oi]) != 0 or len(vals) == 1:
                dom = int(vals[oi])
                break
        if dom is None:
            continue
        rows.append((_resize_gray(row["depth"], 8), dom))
        counts[dom] += 1
    top = [c for c, _ in counts.most_common(4)]
    if len(top) < 4:
        raise RuntimeError(f"depth label classes {counts}")
    X = np.asarray([r[0] for r in rows if r[1] in top], np.float32)
    y = np.asarray([top.index(r[1]) for r in rows if r[1] in top], np.int64)
    idx = np.arange(len(X))
    rng = np.random.default_rng(SEED)
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    tr = _balanced_split(X[idx[:n_train]], y[idx[:n_train]])
    te = _balanced_split(X[idx[n_train:]], y[idx[n_train:]])
    return tr[0], tr[1], te[0], te[1], [f"nyu_seg_{c}" for c in top]


def load_thermal():
    from datasets import load_dataset
    ds = load_dataset("reyrg/thermal-camera", split="train")
    X, y, counts = [], [], Counter()
    for row in ds:
        img = row["image"]
        lab = np.asarray(row["label"])
        if lab.ndim == 3:
            g = lab[..., :3].astype(np.float32).mean(axis=2)
        else:
            g = lab.astype(np.float32)
        mask = g > (g.max() * 0.25) if g.max() > 0 else np.zeros_like(g, bool)
        if mask.sum() < 10:
            continue
        ys, xs = np.where(mask)
        cy = ys.mean() / max(1, g.shape[0] - 1)
        cx = xs.mean() / max(1, g.shape[1] - 1)
        cls = (0 if cy < 0.5 else 2) + (0 if cx < 0.5 else 1)
        X.append(_rgb_gray_feature(img, 4))
        y.append(cls)
        counts[cls] += 1
    if len(set(y)) < 4:
        log(f"thermal quadrants insufficient {counts}; fallback coverage quantiles")
        X, y = [], []
        covs = []
        for row in ds:
            lab = np.asarray(row["label"])
            g = lab[..., :3].astype(np.float32).mean(axis=2) if lab.ndim == 3 else lab.astype(np.float32)
            covs.append(float((g > (g.max() * 0.25)).mean()) if g.max() > 0 else 0.0)
            X.append(_rgb_gray_feature(row["image"], 4))
        qs = np.quantile(covs, [0.25, 0.5, 0.75])
        y = [int(np.searchsorted(qs, c)) for c in covs]
    X, y = np.asarray(X, np.float32), np.asarray(y, np.int64)
    idx = np.arange(len(X))
    rng = np.random.default_rng(SEED)
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    tr = _balanced_split(X[idx[:n_train]], y[idx[:n_train]])
    te = _balanced_split(X[idx[n_train:]], y[idx[n_train:]])
    return tr[0], tr[1], te[0], te[1], ["thermal_quad_0", "thermal_quad_1", "thermal_quad_2", "thermal_quad_3"]


def load_imu():
    zpath = DATA_DIR / "uci_har.zip"
    if not zpath.exists():
        _download("https://archive.ics.uci.edu/static/public/240/human+activity+recognition+using+smartphones.zip", zpath)
    root = DATA_DIR / "uci_har"
    if not root.exists() or not list(root.rglob("X_train.txt")):
        root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(root)
        # UCI HAR zip nests an inner "UCI HAR Dataset.zip"; peel nested zips too.
        for _ in range(3):
            nested = [p for p in root.rglob("*.zip") if p.is_file()]
            if not nested:
                break
            for zp in nested:
                try:
                    with zipfile.ZipFile(zp) as z:
                        z.extractall(zp.parent)
                    zp.unlink()
                except Exception as exc:
                    log(f"imu nested zip skip {zp.name}: {exc}")
    xtr_p = list(root.rglob("X_train.txt"))[0]
    xte_p = list(root.rglob("X_test.txt"))[0]
    ytr_p = list(root.rglob("y_train.txt"))[0]
    yte_p = list(root.rglob("y_test.txt"))[0]
    Xtr = np.loadtxt(xtr_p, dtype=np.float32)
    Xte = np.loadtxt(xte_p, dtype=np.float32)
    ytr = np.loadtxt(ytr_p, dtype=np.int64).reshape(-1) - 1
    yte = np.loadtxt(yte_p, dtype=np.int64).reshape(-1) - 1
    classes = [0, 1, 2, 3]
    sel_tr = np.isin(ytr, classes)
    sel_te = np.isin(yte, classes)
    from sklearn.decomposition import TruncatedSVD
    svd = TruncatedSVD(n_components=64, random_state=SEED)
    Ztr = svd.fit_transform(Xtr[sel_tr])
    Zte = svd.transform(Xte[sel_te])
    tr = _balanced_split(Ztr, ytr[sel_tr])
    te = _balanced_split(Zte, yte[sel_te])
    return tr[0], tr[1], te[0], te[1], ["walk", "walk_up", "walk_down", "sit"]


def load_env():
    zpath = DATA_DIR / "air_quality.zip"
    if not zpath.exists():
        _download("https://archive.ics.uci.edu/static/public/360/air+quality.zip", zpath)
    root = DATA_DIR / "air_quality"
    if not root.exists() or not list(root.rglob("AirQualityUCI.csv")):
        root.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(root)
    csv = list(root.rglob("AirQualityUCI.csv"))[0]
    import pandas as pd
    df = pd.read_csv(csv, sep=";", decimal=",")
    df = df.dropna(axis=1, how="all")
    df = df.replace(-200.0, np.nan)
    target = "CO(GT)"
    if target not in df.columns:
        raise RuntimeError(f"env target missing: {df.columns.tolist()}")
    df[target] = pd.to_numeric(df[target], errors="coerce")
    df = df[df[target].notna() & (df[target] >= 0)].copy()
    yv = df[target].astype(float).to_numpy()
    feats = df.drop(columns=[c for c in ["Date", "Time", target] if c in df.columns])
    feats = feats.apply(pd.to_numeric, errors="coerce")
    feats = feats.fillna(feats.median()).fillna(0.0).astype(np.float32).to_numpy()
    if len(yv) < 100:
        raise RuntimeError(f"env rows too few after cleaning: {len(yv)}")
    qs = np.quantile(yv[: int(len(yv) * 0.72)], [0.25, 0.5, 0.75])
    y = np.searchsorted(qs, yv)
    lags = []
    for lag in range(5):
        if lag == 0:
            lags.append(feats)
        else:
            lags.append(np.vstack([np.repeat(feats[:1], lag, axis=0), feats[:-lag]]))
    F = np.concatenate(lags, axis=1)
    if F.shape[1] < 64:
        F = np.pad(F, ((0, 0), (0, 64 - F.shape[1])))
    else:
        F = F[:, :64]
    F = np.nan_to_num(F)
    n_train = int(len(F) * 0.72)
    tr = _balanced_split(F[:n_train], y[:n_train])
    te = _balanced_split(F[n_train:], y[n_train:])
    return tr[0], tr[1], te[0], te[1], ["co_q1", "co_q2", "co_q3", "co_q4"]


def load_physio():
    path = DATA_DIR / "mitbih.csv"
    if not path.exists():
        _download("https://huggingface.co/datasets/AlexeyK421/ECG_Arrhythmia_Classification_Dataset/resolve/main/MIT-BIH%20Arrhythmia%20Database.csv", path)
    import pandas as pd
    df = pd.read_csv(path)
    label_col = "type" if "type" in df.columns else df.columns[-1]
    top = df[label_col].astype(str).value_counts().head(4).index.tolist()
    df = df[df[label_col].astype(str).isin(top)]
    cols = [c for c in df.columns if c not in ("record", label_col)]
    X = df[cols].apply(pd.to_numeric, errors="coerce").fillna(0.0).astype(np.float32).to_numpy()
    if X.shape[1] >= 64:
        X = X[:, :64]
    else:
        X = np.pad(X, ((0, 0), (0, 64 - X.shape[1])))
    y = np.array([top.index(str(v)) for v in df[label_col]], dtype=np.int64)
    idx = np.arange(len(X))
    rng = np.random.default_rng(SEED)
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    tr = _balanced_split(X[idx[:n_train]], y[idx[:n_train]])
    te = _balanced_split(X[idx[n_train:]], y[idx[n_train:]])
    return tr[0], tr[1], te[0], te[1], top


def load_tactile():
    import zarr
    from huggingface_hub import snapshot_download
    out = DATA_DIR / "tactile_push"
    if not (out / "tactile_trajectories.zarr").exists():
        log("snapshot Tactilesensing-push")
        snapshot_download("GeorgiaTech/Tactilesensing-push", repo_type="dataset", local_dir=str(out))
    z = zarr.open(str(out / "tactile_trajectories.zarr"), mode="r")
    action = np.asarray(z["data/action"][:]).reshape(-1)
    vals = np.unique(action)
    if len(vals) < 2:
        raise RuntimeError(f"tactile action labels constant: {vals}")
    # stratified sample across all action-label folders (3 classes: -1/0/1)
    rng = np.random.default_rng(SEED)
    sel = []
    for v in vals:
        idx = np.where(action == v)[0].copy()
        rng.shuffle(idx)
        sel.extend(idx[:260].tolist())
    sel = sorted(sel)
    state = np.asarray(z["data/state"][sel], dtype=np.float32)
    # state layout: [3978 stacked RGB] + [right 416 + left 416 + chest 187 grayscale]
    arr = state[:, 3978:4997]
    if arr.shape[1] < 1024:
        arr = np.pad(arr, ((0, 0), (0, 1024 - arr.shape[1])))
    arr = arr[:, :1024].reshape(len(arr), 64, 16).mean(axis=2)
    y = np.array([int(np.where(vals == action[i])[0][0]) for i in sel], dtype=np.int64)
    idx = np.arange(len(arr))
    rng.shuffle(idx)
    n_train = int(len(idx) * 0.72)
    tr = _balanced_split(arr[idx[:n_train]], y[idx[:n_train]])
    te = _balanced_split(arr[idx[n_train:]], y[idx[n_train:]])
    return tr[0], tr[1], te[0], te[1], [str(v) for v in vals]


LOADERS = {
    "text": load_text, "image": load_image, "audio": load_audio, "video": load_video,
    "event": load_event, "depth": load_depth, "thermal": load_thermal,
    "imu": load_imu, "tactile": load_tactile, "env": load_env, "physio": load_physio,
}


# ----------------------------- torch spiking model -----------------------------

def _torch():
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
    return torch, nn, F


def _build_models(d_in: int, n_classes: int, hidden: int = 128, steps: int = 8):
    torch, nn, F = _torch()

    class SurrogateSpike(torch.autograd.Function):
        @staticmethod
        def forward(ctx, v, th, scale):
            ctx.save_for_backward(v)
            ctx.th, ctx.scale = th, scale
            return (v >= th).float()

        @staticmethod
        def backward(ctx, grad_out):
            v, = ctx.saved_tensors
            sg = torch.sigmoid(ctx.scale * (v - ctx.th))
            return grad_out * sg * ctx.scale, None, None

    class LIF(nn.Module):
        def __init__(self):
            super().__init__()
            self.decay = LIF_DECAY
            self.th = LIF_THRESHOLD

        def forward(self, x, mem):
            mem = self.decay * mem + x
            s = SurrogateSpike.apply(mem, self.th, 2.0)
            mem = mem - self.th * s.detach()
            return s, mem

    class Teacher(nn.Module):
        def __init__(self):
            super().__init__()
            self.net = nn.Sequential(nn.Linear(d_in, hidden), nn.ReLU(),
                                     nn.Linear(hidden, hidden), nn.ReLU(),
                                     nn.Linear(hidden, n_classes))

        def forward(self, x):
            return self.net(x)

    class SpikeNet(nn.Module):
        def __init__(self):
            super().__init__()
            self.fc1 = nn.Linear(d_in, hidden)
            self.lif1 = LIF()
            self.fc2 = nn.Linear(hidden, hidden)
            self.lif2 = LIF()
            self.out = nn.Linear(hidden, n_classes)
            self.steps = steps

        def forward(self, x, return_stats=False):
            b = x.shape[0]
            m1 = torch.zeros(b, hidden, device=x.device)
            m2 = torch.zeros(b, hidden, device=x.device)
            logits = 0.0
            rate1 = x.new_zeros(())
            rate2 = x.new_zeros(())
            for _ in range(self.steps):
                cur1 = self.fc1(x)
                s1, m1 = self.lif1(cur1, m1)
                cur2 = self.fc2(s1)
                s2, m2 = self.lif2(cur2, m2)
                logits = logits + self.out(s2)
                rate1 = rate1 + s1.mean()
                rate2 = rate2 + s2.mean()
            logits = logits / self.steps
            rate_mean = (rate1 + rate2) / (2 * self.steps)
            stats = {
                "firing_rate": float(rate_mean.detach().cpu()),
                "layer1_firing_rate": float((rate1 / self.steps).detach().cpu()),
                "layer2_firing_rate": float((rate2 / self.steps).detach().cpu()),
            }
            return (logits, stats, rate_mean) if return_stats else logits

    return Teacher(), SpikeNet()


def _train_one(name: str, Xtr, ytr, Xte, yte, epochs: int, hidden: int, steps: int, device: str):
    torch, nn, F = _torch()
    n_classes = int(max(ytr.max(), yte.max()) + 1)
    # z-score from train, clip
    mu = Xtr.mean(axis=0, keepdims=True)
    sd = Xtr.std(axis=0, keepdims=True) + 1e-5
    Xtr = np.clip((Xtr - mu) / sd, -5, 5).astype(np.float32)
    Xte = np.clip((Xte - mu) / sd, -5, 5).astype(np.float32)
    xtr = torch.tensor(Xtr, device=device)
    ytr_t = torch.tensor(ytr, device=device)
    xte = torch.tensor(Xte, device=device)
    yte_t = torch.tensor(yte, device=device)

    torch.manual_seed(SEED)
    teacher, _ = _build_models(Xtr.shape[1], n_classes, hidden, steps)
    teacher = teacher.to(device)
    opt = torch.optim.Adam(teacher.parameters(), lr=2e-3)
    bs = 64
    n = len(xtr)
    for ep in range(epochs):
        perm = torch.randperm(n, device=device)
        for i in range(0, n, bs):
            idx = perm[i:i + bs]
            loss = F.cross_entropy(teacher(xtr[idx]), ytr_t[idx])
            opt.zero_grad(); loss.backward(); opt.step()
    teacher.eval()
    with torch.no_grad():
        teacher_logits = teacher(xtr)
        teacher_soft = F.softmax(teacher_logits, dim=1)
        teacher_train_acc = (teacher_logits.argmax(1) == ytr_t).float().mean().item()
        t_acc = (teacher(xte).argmax(1) == yte_t).float().mean().item()

    _, student_ce = _build_models(Xtr.shape[1], n_classes, hidden, steps)
    student_ce = student_ce.to(device)
    opt = torch.optim.Adam(student_ce.parameters(), lr=2e-3)
    for ep in range(epochs):
        perm = torch.randperm(n, device=device)
        for i in range(0, n, bs):
            idx = perm[i:i + bs]
            logits, _, fr = student_ce(xtr[idx], return_stats=True)
            loss = F.cross_entropy(logits, ytr_t[idx]) + FIRING_BETA * (fr - FIRING_TARGET) ** 2
            opt.zero_grad(); loss.backward(); opt.step()
    student_ce.eval()
    with torch.no_grad():
        ce_logits, ce_stats, _ = student_ce(xte, return_stats=True)
        ce_acc = (ce_logits.argmax(1) == yte_t).float().mean().item()
        ce_train_acc = (student_ce(xtr).argmax(1) == ytr_t).float().mean().item()

    torch.manual_seed(SEED + 1)
    _, student_kd = _build_models(Xtr.shape[1], n_classes, hidden, steps)
    student_kd = student_kd.to(device)
    opt = torch.optim.Adam(student_kd.parameters(), lr=2e-3)
    alpha = KD_ALPHA
    temp = KD_TEMP
    for ep in range(epochs):
        perm = torch.randperm(n, device=device)
        for i in range(0, n, bs):
            idx = perm[i:i + bs]
            logits, _, fr = student_kd(xtr[idx], return_stats=True)
            ce = F.cross_entropy(logits, ytr_t[idx])
            kd = F.kl_div(F.log_softmax(logits / temp, dim=1),
                          F.softmax(teacher_logits[idx] / temp, dim=1),
                          reduction="batchmean") * (temp * temp)
            loss = ce + alpha * kd + FIRING_BETA * (fr - FIRING_TARGET) ** 2
            opt.zero_grad(); loss.backward(); opt.step()
    student_kd.eval()
    with torch.no_grad():
        kd_logits, kd_stats, _ = student_kd(xte, return_stats=True)
        kd_acc = (kd_logits.argmax(1) == yte_t).float().mean().item()
        kd_train_acc = (student_kd(xtr).argmax(1) == ytr_t).float().mean().item()

    gap = kd_acc - t_acc
    retention = kd_acc / max(t_acc, 1e-6)
    pass_gate = bool(gap >= -0.05 and 0.02 <= kd_stats["firing_rate"] <= 0.60 and retention >= 0.85)
    return {
        "modality": name,
        "n_train": int(len(xtr)),
        "n_test": int(len(xte)),
        "classes": n_classes,
        "teacher_acc": round(float(t_acc), 4),
        "teacher_train_acc": round(float(teacher_train_acc), 4),
        "student_ce_acc": round(float(ce_acc), 4),
        "student_ce_train_acc": round(float(ce_train_acc), 4),
        "student_kd_acc": round(float(kd_acc), 4),
        "student_kd_train_acc": round(float(kd_train_acc), 4),
        "acc_gap_vs_teacher": round(float(gap), 4),
        "distill_retention_vs_teacher": round(float(retention), 4),
        "firing_rate": round(float(kd_stats["firing_rate"]), 4),
        "layer1_firing_rate": round(float(kd_stats["layer1_firing_rate"]), 4),
        "layer2_firing_rate": round(float(kd_stats["layer2_firing_rate"]), 4),
        "direct_ce_firing_rate": round(float(ce_stats["firing_rate"]), 4),
        "estimated_energy_proxy": round(float(kd_stats["firing_rate"] * steps), 4),
        "gate_pass": pass_gate,
        "weights": {
            "student_kd": {k: v.detach().cpu().numpy().tolist() for k, v in student_kd.state_dict().items()},
        } if False else {},
    }, {"student_kd": {k: v.detach().cpu().numpy() for k, v in student_kd.state_dict().items()},
        "teacher": {k: v.detach().cpu().numpy() for k, v in teacher.state_dict().items()},
        "input_mu": mu.squeeze(0), "input_sd": sd.squeeze(0), "classes": n_classes,
        "modality": name}


def run_gate(modalities, per_class_note="120/50", epochs=80, hidden=128, steps=8, max_modalities=None):
    torch, _, _ = _torch()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    log(f"device={device} gpu={torch.cuda.get_device_name(0) if torch.cuda.is_available() else 'none'}")
    rows, all_weights = [], {}
    for name in modalities:
        if max_modalities and len(rows) >= max_modalities:
            break
        t0 = time.time()
        try:
            Xtr, ytr, Xte, yte, classes = LOADERS[name]()
            log(f"{name}: train={Xtr.shape} test={Xte.shape} classes={classes} load={time.time()-t0:.1f}s")
            ep, hd, st = MODALITY_BUDGET.get(name, (epochs, hidden, steps))
            row, w = _train_one(name, Xtr, ytr, Xte, yte, ep, hd, st, device)
            row["epochs"] = ep
            row["hidden"] = hd
            row["steps"] = st
            row["load_and_train_s"] = round(time.time() - t0, 1)
            row["class_names"] = classes
            rows.append(row)
            all_weights[name] = w
            log(f"{name}: teacher={row['teacher_acc']} student_ce={row['student_ce_acc']} "
                f"student_kd={row['student_kd_acc']} gap={row['acc_gap_vs_teacher']} "
                f"fire={row['firing_rate']} pass={row['gate_pass']}")
        except Exception as exc:
            import traceback
            log(f"{name}: FAILED {type(exc).__name__}: {exc}")
            traceback.print_exc()
            rows.append({"modality": name, "error": f"{type(exc).__name__}: {exc}", "gate_pass": False})
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
    passed = sum(1 for r in rows if r.get("gate_pass"))
    rep = {
        "ok": len(rows) == len(modalities),
        "engine": "amika-neuron-level-lif-realdata-torch",
        "dataset_mode": "11 real public datasets, handcrafted 64-d features, small-scale controlled gate",
        "modalities": modalities,
        "rows": rows,
        "passed": passed,
        "total": len(modalities),
        "gate_pass": passed == len(modalities),
        "device": device,
        "gpu": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "epochs": epochs,
        "hidden": hidden,
        "steps": steps,
        "lif_threshold": LIF_THRESHOLD,
        "lif_decay": LIF_DECAY,
        "kd_alpha": KD_ALPHA,
        "kd_temp": KD_TEMP,
        "firing_target": FIRING_TARGET,
        "firing_beta": FIRING_BETA,
        "seed": SEED,
        "elapsed_s": round(time.time() - (getattr(run_gate, "_start", time.time())), 1),
        "honesty": ("真实公开数据集 + 手工 64 维特征 + 小规模脉冲 LIF 分类器；"
                    "不是完整 V4/80M Transformer 替换训练，不代表生物神经元级智能；"
                    "门禁通过前不替换线上权重。"),
    }
    return rep, all_weights


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="output/neuron_real_gate.json")
    ap.add_argument("--weights", default="output/neuron_real_weights.pt")
    ap.add_argument("--epochs", type=int, default=80)
    ap.add_argument("--hidden", type=int, default=128)
    ap.add_argument("--steps", type=int, default=8)
    ap.add_argument("--modalities", default=",".join(MODALITIES))
    ap.add_argument("--max-modalities", type=int, default=0)
    ap.add_argument("--kd-alpha", type=float, default=None)
    ap.add_argument("--firing-beta", type=float, default=None)
    ap.add_argument("--firing-target", type=float, default=None)
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    global KD_ALPHA, FIRING_BETA, FIRING_TARGET, SEED
    if a.kd_alpha is not None: KD_ALPHA = a.kd_alpha
    if a.firing_beta is not None: FIRING_BETA = a.firing_beta
    if a.firing_target is not None: FIRING_TARGET = a.firing_target
    if a.seed is not None: SEED = a.seed
    run_gate._start = time.time()
    mods = [m.strip() for m in a.modalities.split(",") if m.strip()]
    rep, weights = run_gate(mods, epochs=a.epochs, hidden=a.hidden, steps=a.steps,
                            max_modalities=a.max_modalities or None)
    outp = Path(a.out); outp.parent.mkdir(parents=True, exist_ok=True)
    outp.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    if weights:
        import torch
        wp = Path(a.weights); wp.parent.mkdir(parents=True, exist_ok=True)
        torch.save({"report": rep, "weights": weights}, str(wp))
        log(f"saved weights {wp} ({wp.stat().st_size / 1e6:.2f} MB)")
    print("NEURON_REAL_GATE", json.dumps({k: rep[k] for k in ("gate_pass", "passed", "total", "device", "gpu", "elapsed_s")}, ensure_ascii=False), flush=True)
    for r in rep["rows"]:
        if "error" in r:
            print(f"  {r['modality']}: ERROR {r['error']}", flush=True)
        else:
            print(f"  {r['modality']}: teacher={r['teacher_acc']} kd={r['student_kd_acc']} "
                  f"gap={r['acc_gap_vs_teacher']} fire={r['firing_rate']} pass={r['gate_pass']}", flush=True)
    return 0 if rep["gate_pass"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
