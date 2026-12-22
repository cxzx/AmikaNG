import numpy as np

from amika_ng.selfmodel import speech_asr as A
from amika_ng.selfmodel import speech_corpus as sc


def test_ctc_loss_gradient_matches_finite_difference():
    rng = np.random.default_rng(1)
    logits = rng.normal(size=(5, 4))
    labels = np.array([1, 2], dtype=np.int64)
    loss, grad = A.ctc_loss_grad(logits, labels)
    eps = 1e-5
    max_err = 0.0
    for i in range(logits.shape[0]):
        for j in range(logits.shape[1]):
            lp = logits.copy()
            lp[i, j] += eps
            l1, _ = A.ctc_loss_grad(lp, labels)
            lm = logits.copy()
            lm[i, j] -= eps
            l2, _ = A.ctc_loss_grad(lm, labels)
            num = (l1 - l2) / (2 * eps)
            max_err = max(max_err, abs(num - float(grad[i, j])))
    assert loss > 0
    assert max_err < 1e-4


def test_strided_frame_features_match_full_slice():
    sr = sc.SR
    t = np.arange(sr, dtype=np.float64) / sr
    x = 0.3 * np.sin(2 * np.pi * 220.0 * t) + 0.1 * np.sin(2 * np.pi * 900.0 * t)
    full = sc.frame_features(x, stride=1)[::10]
    fast = sc.frame_features(x, stride=10)
    assert full.shape == fast.shape
    max_diff = 0.0
    for i in range(full.shape[0]):
        for j in range(full.shape[1]):
            max_diff = max(max_diff, abs(float(full[i, j]) - float(fast[i, j])))
    assert max_diff < 1e-9


def test_mel_frames_shape_and_finite():
    sr = sc.SR
    t = np.arange(sr, dtype=np.float64) / sr
    x = 0.3 * np.sin(2 * np.pi * 220.0 * t)
    frames = A.extract_frames(x)
    assert frames.shape[1] == A.FRAME_DIM == A.N_MELS
    assert frames.shape[0] > 30
    ok = True
    for i in range(frames.shape[0]):
        for j in range(frames.shape[1]):
            v = float(frames[i, j])
            if v != v or v in (float("inf"), float("-inf")):
                ok = False
    assert ok


def test_greedy_decode_and_cer():
    vocab = ["<blank>", "a", "b"]
    logits = np.array([
        [5.0, 0.0, 0.0],
        [0.0, 4.0, 0.0],
        [0.0, 4.0, 0.0],
        [5.0, 0.0, 0.0],
        [0.0, 0.0, 4.0],
    ])
    assert A.greedy_decode(logits, vocab) == "ab"
    assert A.cer("ab", "ab") == 0.0
    assert abs(A.cer("ab", "a") - 0.5) < 1e-9


def test_context_features_shape():
    frames = np.arange(5 * A.FRAME_DIM, dtype=np.float64).reshape(5, A.FRAME_DIM)
    ctx = A.context_features(frames)
    assert ctx.shape == (5, A.INPUT_DIM)
    assert A.INPUT_DIM == A.FRAME_DIM * (2 * A.CTX + 1)