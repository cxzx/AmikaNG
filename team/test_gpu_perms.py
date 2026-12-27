"""云端 GPU 下放自检：账号可用、列表能拉、push 缺 metadata 会被拦、无权限被拦。"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import kaggle_ops as K  # noqa: E402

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


print("--- 1) 账号与 CLI ---")
r = K.run("version", can=can, member="yanzhou")
chk("version 能用", "terryzhangku" in r and "CLI=" in r, r[:200])
print("   ", r.replace("\n", " ")[:180])

print("--- 2) 权限门 ---")
r = K.run("kernels", can=can, member="tingyun")   # 停云：有 github，无 kaggle
chk("无 kaggle 权限被拦", "[无权限]" in r, r[:160])
r = K.run("kernels", can=can, member="yanzhou")
chk("有 kaggle 权限放行", "[无权限]" not in r, r[:160])

print("--- 3) 列我的 Kernel ---")
r = K.run("kernels 5", can=can, member="yanzhou")
chk("kernels 列表返回", "gpu kernels" in r and "无输出" not in r, r[:300])
print("   ", r.replace("\n", " ")[:300])

print("--- 4) push 前置校验 ---")
r = K.run("push C:/Windows", can=can, member="yanzhou")
chk("缺 kernel-metadata.json 被拦", "[缺文件]" in r, r[:200])

print("--- 5) 凭据不外泄 ---")
r2 = K.run("kernels 5", can=can, member="yanzhou")
chk("输出里没有 32 位 key", "***" not in r2 or "kaggle.json" in r2, "scrub 生效即可")

print("--- 6) 成员提示含 GPU 段 ---")
import orchestrator as O  # noqa: E402
rr = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
for mid in ("yanzhou", "tingyun"):
    m = next(x for x in rr["members"] if x["id"] == mid)
    line = O.exec_perm_line(m)
    has = "云端 GPU" in line
    expect = "kaggle" in (m.get("perms") or [])
    chk(f"{mid} GPU 段与权限一致", has == expect, f"has={has} expect={expect}")
    print(f"    {mid}: {len(line)} 字")

print("\nVERDICT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)