import json
import sys
from pathlib import Path

sys.path.insert(0, r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
import kaggle_ops as K

print("=== 拉 GPU 产物 ===")
print(K.run("output terryzhangku/amika-gpu-smoke", can=lambda m, p: True, member="main"))

j = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\out\terryzhangku_amika-gpu-smoke\gpu_smoke.json")
if j.is_file():
    print("=== gpu_smoke.json ===")
    print(json.dumps(json.loads(j.read_text(encoding="utf-8")), ensure_ascii=False, indent=2))
else:
    print("未找到 gpu_smoke.json，目录内容：",
          [p.name for p in j.parent.glob("*")] if j.parent.is_dir() else "目录不存在")

print("\n=== 网关 providers ===")
cfg = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\runtime\amika_cp\config.json")
c = json.loads(cfg.read_text(encoding="utf-8"))
pv = c.get("providers") or {}
for k, v in pv.items():
    ms = v.get("models") or []
    tag = "enabled" if v.get("enabled") else "off"
    print(f"{k}: {tag} | base={str(v.get('base_url'))[:50]} | models={ms}")
print("\n顶层键：", list(c.keys())[:12])