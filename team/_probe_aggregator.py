import json
import urllib.request
from pathlib import Path

cfg = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
c = json.loads(cfg.read_text(encoding="utf-8"))
prov = {v.get("name"): v for v in c["providers"] if isinstance(v, dict)}
for nm in ("glm", "deepseekmc"):
    v = prov.get(nm) or {}
    key = v.get("api_key") or v.get("key") or ""
    base = (v.get("base_url") or "").rstrip("/")
    print(f"--- {nm} base={base} key={'(有,长度%d)' % len(key) if key else '(无)'} ---")
    if not (key and base):
        continue
    try:
        req = urllib.request.Request(base + "/models", headers={
            "Authorization": "Bearer " + key, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=25) as r:
            d = json.loads(r.read().decode("utf-8", errors="replace"))
        ids = [x.get("id") for x in (d.get("data") or [])]
        print("   模型数:", len(ids))
        cl = [i for i in ids if i and "claude" in i.lower()]
        print("   含 claude:", cl[:12] or "无")
        print("   全部（前 30）:", ids[:30])
    except Exception as e:  # noqa: BLE001
        print("   失败:", type(e).__name__, str(e)[:140])