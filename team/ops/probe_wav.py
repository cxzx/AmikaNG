import wave, sys, numpy as np, os

def read(path):
    w = wave.open(path, 'rb')
    fr = w.getframerate(); n = w.getnframes(); ch = w.getnchannels(); sw = w.getsampwidth()
    raw = w.readframes(n); w.close()
    a = np.frombuffer(raw, dtype=np.int16 if sw == 2 else np.int32).astype(np.float32)
    if sw == 4: a /= 2147483648.0
    else: a /= 32768.0
    if ch > 1: a = a.reshape(-1, ch).mean(axis=1)
    return a, fr

def f0(a, fr, lo=70, hi=400):
    a = a - a.mean()
    if len(a) < 4000: return 0
    seg = a[len(a)//3: len(a)//3 + 8000]
    seg = seg * np.hanning(len(seg))
    ac = np.correlate(seg, seg, mode='full')[len(seg)-1:]
    lo_l = int(fr/hi); hi_l = int(fr/lo)
    if hi_l >= len(ac): return 0
    k = np.argmax(ac[lo_l:hi_l]) + lo_l
    return fr/k if k else 0

for p in sys.argv[1:]:
    a, fr = read(p)
    print(os.path.basename(p), 'sr', fr, 'dur %.2fs' % (len(a)/fr), 'rms %.3f' % float(np.sqrt((a**2).mean())), 'F0 %.0f Hz' % f0(a, fr))