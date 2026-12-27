import json
from pathlib import Path

cfg = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
c = json.loads(cfg.read_text(encoding="utf-8"))
for v in c["providers"]:
    if v.get("name") in ("copilot", "amika-super", "deepseek-web"):
        print("=== ", v.get("name"), " ===")
        print(json.dumps(v, ensure_ascii=False, indent=2)[:1800])
        print()

print("=== routing / model_map 相关键 ===")
for k in c:
    if any(w in k.lower() for w in ("rout", "map", "alias", "model")):
        print(k, "->", json.dumps(c[k], ensure_ascii=False)[:600])