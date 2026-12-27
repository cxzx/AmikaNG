"""GitHub 平台能力下放自检：只读开放、写操作按 perms 拦、release 强制 draft+confirm。"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import github_ops as G  # noqa: E402

ok = True


def chk(name, cond, extra=""):
    global ok
    ok = ok and bool(cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {extra}"))


def can(member, perm):
    # 与 orchestrator._allowed 同口径：read 人人有，其余查 roster
    if perm == "read" or not member:
        return True
    r = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
    m = next((x for x in r["members"] if x["id"] == member), None)
    perms = (m or {}).get("perms") or []
    # read 也算通过（只读动作）
    return perm in perms or "read" in perms


print("--- 1) token 解析 ---")
t = G.token()
chk("token 可解析", bool(t) and len(t) > 20, str(t)[:6])

print("--- 2) 只读操作人人可用 ---")
r = G.run("repo", can=can, member="shouzhuo")   # 守拙只有 meet/gui
chk("守拙可读 repo 信息", "[无权限]" not in r and "cxzx/AmikaNG" in r, r[:200])
print("   ", r.replace("\n", " ")[:160])

r = G.run("issue list", can=can, member="shouzhuo")
chk("守拙可列 issue", "[无权限]" not in r, r[:200])
print("   ", r.replace("\n", " ")[:160])

r = G.run("ci", can=can, member="shouzhuo")
chk("守拙可看 CI", "[无权限]" not in r, r[:200])
print("   ", r.replace("\n", " ")[:200])

print("--- 3) 写操作按权限拦 ---")
r = G.run("issue create 测试标题 | 测试正文", can=can, member="shouzhuo")
chk("守拙建 issue 被拦", "[无权限]" in r, r[:160])

r = G.run("pr create 测试 | feat/x | main", can=can, member="xuanpu")
chk("玄圃(无 issue 权限)提 PR 被拦", "[无权限]" in r, r[:160])

r = G.run("ci rerun 1", can=can, member="yanzhou")
chk("砚舟(无 ci 权限)重跑 CI 被拦", "[无权限]" in r, r[:160])

print("--- 4) release 双保险 ---")
r = G.run("release create v9.9.9 | 测试 | 说明", can=can, member="moyan")
chk("墨岩不带 --confirm 也被拦", "[拦下]" in r, r[:200])
r = G.run("release create v9.9.9 | 测试 | 说明 --confirm", can=can, member="bailu")
chk("白露(无 release 权限)被拦", "[无权限]" in r, r[:160])

print("--- 5) 成员提示包含 GitHub 能力 ---")
import orchestrator as O  # noqa: E402
r2 = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
for mid in ("moyan", "songjian", "shouzhuo"):
    m = next(x for x in r2["members"] if x["id"] == mid)
    line = O.exec_perm_line(m)
    chk(f"{mid} 提示含 GitHub 段", "GitHub" in line, line[:80])
    print(f"    {mid}: {len(line)} 字")

print("\nVERDICT:", "PASS" if ok else "FAIL")
sys.exit(0 if ok else 1)