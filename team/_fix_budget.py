from pathlib import Path

p = Path("orchestrator.py")
s = p.read_text(encoding="utf-8")

a = s.count("read_budget=45000, read_per_file=30000")
s = s.replace("read_budget=45000, read_per_file=30000",
              "read_budget=22000, read_per_file=12000")

old_mt = 'mt = 16000 if cmodel.startswith("glm") else 7000'
new_mt = 'mt = 16000 if cmodel.startswith("glm") else 9000'
b = s.count(old_mt)
s = s.replace(old_mt, new_mt)

p.write_text(s, encoding="utf-8")
print("read_budget sites:", a, "| max_tokens sites:", b)