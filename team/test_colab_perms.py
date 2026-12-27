"""Colab 下放自检：权限门、status 可读、relay 前置检查、起浏览器后 relay 能点着。"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import colab_ops as C  # noqa: E402

ok = True


def chk(name, cond, extra=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {extra}"))


def can(member, perm):
    if perm == "read" or not member:
        return True
    r = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
    m = next((x for x in r["members"] if x["id"] == member), None)
    return perm in ((m or {}).get("perms") or [])


print("--- 1) 权限门 ---")
r = C.run("status", can=can, member="tingyun")
chk("停云(无 colab)被拦", "[无权限]" in r, r[:160])
r = C.run("status", can=can, member="yanzhou")
chk("砚舟(有 colab)放行", "[无权限]" not in r, r[:200])
print("   ", r.replace("\n", " ")[:220])

print("--- 2) relay 前置检查（CDP 未开应提示先 start）---")
alive, _ = C.cdp_alive()
r = C.run("relay", can=can, member="yanzhou")
if not alive:
    chk("CDP 未开时 relay 提示先 start", "前置不满足" in r, r[:200])
else:
    chk("CDP 已开时 relay 直接可用", "colab relay" in r, r[:200])
print("   ", r.replace("\n", " ")[:200])

print("--- 3) 起浏览器 ---")
t0 = time.time()
r = C.run("start", can=can, member="yanzhou")
print("   ", r.replace("\n", " ")[:260])
alive2, info2 = C.cdp_alive()
chk("CDP 起来了", alive2, info2)
print(f"    (耗时 {time.time()-t0:.0f}s)")

print("--- 4) 起浏览器后 relay 可点 ---")
if alive2:
    r = C.run("relay", can=can, member="yanzhou")
    chk("relay 已启动并回 pid", "pid=" in r, r[:240])
    print("   ", r.replace("\n", " ")[:300])

print("--- 5) 成员提示含 Colab 段 ---")
import orchestrator as O  # noqa: E402
rr = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
for mid in ("yanzhou", "tingyun"):
    m = next(x for x in rr["members"] if x["id"] == mid)
    line = O.exec_perm_line(m)
    has = "Colab Pro" in line
    expect = "colab" in (m.get("perms") or [])
    chk(f"{mid} Colab 段与权限一致", has == expect, f"has={has} expect={expect}")
    print(f"    {mid}: {len(line)} 字")

print("\nVERDICT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)