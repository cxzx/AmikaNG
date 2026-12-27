import sys
import time

sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
import orchestrator as O

for m in ("claude-sonnet-5.5", "claude-opus-5.5", "claude-fable-5"):
    t0 = time.time()
    try:
        txt = O.call_model(m, [{"role": "user", "content": "只回四个字：通道正常"}],
                           max_tokens=64, temperature=0, retries=1, timeout=90,
                           member="moyan", tag="claude_probe")
        print(f"{m}: OK {time.time()-t0:.1f}s -> {txt.strip()[:40]!r}")
    except Exception as e:  # noqa: BLE001
        print(f"{m}: FAIL {time.time()-t0:.1f}s -> {type(e).__name__}: {str(e)[:120]}")