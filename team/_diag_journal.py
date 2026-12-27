import json
from pathlib import Path

p = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\logs\journal.jsonl")
raw = p.read_bytes()
print("size:", len(raw), "CRLF:", raw.count(b"\r\n"), "LF:", raw.count(b"\n"))
lines = raw.split(b"\n")
bad = []
ok = 0
for i, ln in enumerate(lines, 1):
    s = ln.strip()
    if not s:
        continue
    try:
        obj = json.loads(s.decode("utf-8"))
        if not isinstance(obj, dict):
            bad.append((i, "not-obj", s[:120]))
        else:
            ok += 1
    except Exception as e:
        bad.append((i, type(e).__name__, s[:160]))
print("good:", ok, "bad:", len(bad))
for b in bad[:8]:
    print(b)
# 坏行是否含替换字符
uc = sum(1 for ln in lines if b"\xef\xbf\xbd" in ln)
print("lines with U+FFFD:", uc)
# 尾部是否截断（最后一行不以 } 结尾）
tail = [l for l in lines if l.strip()][-1]
print("last line tail:", tail[-80:])