import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:5800/v1/chat/completions"
MODELS = ["deepseek-v4-pro", "deepseek-v4.1-flash-1214", "glm-5.3", "glm-5.3-flash",
          "claude-sonnet-5.5", "gpt-6.2-sol"]


def probe(model: str) -> str:
    body = json.dumps({
        "model": model,
        "messages": [{"role": "user", "content": "只回复两个字：可用"}],
        "max_tokens": 20,
    }).encode()
    req = urllib.request.Request(BASE, data=body,
                                 headers={"Content-Type": "application/json"})
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as r:
            d = json.loads(r.read().decode("utf-8"))
        txt = (d.get("choices") or [{}])[0].get("message", {}).get("content", "")
        return f"OK   {time.time()-t0:5.1f}s  {str(txt)[:40]!r}"
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        return f"FAIL {time.time()-t0:5.1f}s  HTTP {e.code}  {raw[:150]}"
    except Exception as e:  # noqa: BLE001
        return f"FAIL {time.time()-t0:5.1f}s  {type(e).__name__}: {str(e)[:120]}"


for m in MODELS:
    print(f"{m:26s} {probe(m)}", flush=True)