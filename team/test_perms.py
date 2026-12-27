"""权限下放自检：按 perms 真的放行/拦截，并验证 train 长任务通道能后台起来。"""
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import orchestrator as O  # noqa: E402

REPO = Path(O.CODE_ROOT)
ok_all = True


def chk(name, cond, extra=""):
    global ok_all
    ok_all = ok_all and bool(cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <- {extra}"))


print("--- 1) shell 权限：只读 git 放行给所有人，写操作要 git 权限 ---")
r1 = O.run_shell("git status --short", REPO, tag="permtest", member="shouzhuo")
chk("无 git 权限也能 git status", "[无权限]" not in r1, r1[:160])

r2 = O.run_shell("git commit -m test", REPO, tag="permtest", member="shouzhuo")
chk("无 git 权限被拦 git commit", "[无权限]" in r2, r2[:160])

r3 = O.run_shell("git commit -m test", REPO, tag="permtest", member="yanzhou")
chk("有 git 权限放行 git commit", "[无权限]" not in r3, r3[:160])

print("--- 2) shell 权限：跑 pytest 要 code ---")
r4 = O.run_shell("pytest --version", REPO, tag="permtest", member="shouzhuo")
chk("无 code 权限被拦 pytest", "[无权限]" in r4, r4[:160])

r5 = O.run_shell("pytest --version", REPO, tag="permtest", member="bailu")
chk("有 code 权限放行 pytest", "[无权限]" not in r5, r5[:160])

print("--- 3) shell 权限：跑训练脚本要 train ---")
r6 = O.run_shell("python experiments/_verify_replay_nested.py", REPO, tag="permtest", member="bailu")
chk("无 train 权限被拦训练脚本", "[无权限]" in r6, r6[:160])

print("--- 4) 危险命令仍然拦 ---")
r7 = O.run_shell("shutdown /s", REPO, tag="permtest", member="moyan")
chk("shutdown 被拦", "[拒绝]" in r7, r7[:160])

print("--- 5) train 长任务通道 ---")
started = time.time()
r8 = O.run_train("python -c \"import time;print('boot');time.sleep(3);print('done')\"",
                 REPO, tag="permtest", member="yanzhou")
chk("train 通道返回 pid", "pid=" in r8, r8[:200])
chk("train 通道抓到日志", "boot" in r8, r8[:200])
logs = sorted((HERE / "logs").glob("train-permtest-*.log"))
chk("日志文件落盘", bool(logs), str(logs))
print("   ", (r8 or "").splitlines()[0] if r8 else "")
print(f"    (耗时 {time.time()-started:.0f}s)")

r9 = O.run_train("python -c \"print(1)\"", REPO, tag="permtest", member="shouzhuo")
chk("无 train 权限被拦 train", "[无权限]" in r9, r9[:160])

print("--- 6) 成员提示里能看到各自权限 ---")
import json  # noqa: E402
roster = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
exec_perms = {"code", "train", "git", "review", "deploy", "dispatch", "hire", "report", "spend"}
for mid in ("yanzhou", "shouzhuo"):
    m = next(x for x in roster["members"] if x["id"] == mid)
    line = O.exec_perm_line(m)
    has_exec = bool(set(m.get("perms") or []) & exec_perms)
    # 有执行权限的人必须看到说明；纯参会岗（只有 meet/gui）为空是正确行为
    chk(f"{mid} 提示与权限匹配",
        (len(line.strip()) > 0) if has_exec else (line.strip() == ""),
        line[:80])
    print(f"    {mid}: {len(line)} 字, perms={m.get('perms')}")

print("\nVERDICT:", "PASS" if ok_all else "FAIL")
sys.exit(0 if ok_all else 1)