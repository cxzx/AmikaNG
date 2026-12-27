"""自检：研发 / 开发 / 训练权限是否真的下放到全队，且没有把权限门拆掉。

判定标准：
1) 13 人全部持有 code / review / git / train；
2) 命令→权限映射没跑偏（只读 git 免权、写 git 要 git、pytest 要 code、训练要 train）；
3) 每个成员用自己身份跑真实只读命令都能过；
4) 不存在的成员（ghost）仍被拦——下放 ≠ 拆门；
5) 真实跑一次 pytest（开发权）；
6) 真实起一次训练进程（训练权），回 pid 与日志。
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import orchestrator as O  # noqa: E402

PY = sys.executable
REPO = Path(O.CODE_ROOT)
ROSTER = Path(__file__).resolve().parent / "roster.json"
NEED = ["code", "review", "git", "train"]

rows = []


def check(name, ok, note=""):
    rows.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (("  <- " + str(note)[:220]) if note else ""))


def main():
    roster = json.loads(ROSTER.read_text(encoding="utf-8"))
    members = roster["members"]

    print("--- 1) 全员四项研发权限 ---")
    missing_total = []
    for m in members:
        miss = [p for p in NEED if p not in (m.get("perms") or [])]
        if miss:
            missing_total.append((m["id"], miss))
    check(f"13 人全含 {','.join(NEED)}", not missing_total, missing_total)
    check("成员数 = 13", len(members) == 13, len(members))

    print("--- 2) 命令→权限映射 ---")
    cases = [
        ("git status --short", "read", "只读 git 免权"),
        ("git commit -m x", "git", "写 git 要 git"),
        ("pytest tests -q", "code", "pytest 要 code"),
        ("python experiments/train_capability_router.py", "train", "训练脚本要 train"),
        ("python -m ppo_run", "train", "ppo 要 train"),
    ]
    for cmd, want, label in cases:
        low = cmd.lower()
        got = O._perm_for_cmd(low.split()[0], low)
        check(f"{label}（{got}）", got == want, f"want={want} got={got}")

    print("--- 3) 13 人各跑真实只读命令 ---")
    bad = []
    for m in members:
        mid = m["id"]
        out = O.run_shell("git status --short", REPO, tag="permcheck", member=mid)
        if "[无权限]" in out or "[拒绝]" in out or "[执行失败]" in out:
            bad.append((mid, out.splitlines()[0]))
    check("全员放行 git status", not bad, bad)
    print(f"    当前工作区改动行数：{len(out.strip().splitlines()) - 2 if out.strip() else 0}")

    print("--- 4) 下放不等于拆门（ghost 应被拦）---")
    g1 = O.run_shell("pytest tests -q", REPO, tag="permcheck", member="ghost")
    g2 = O.run_shell("python experiments/train_capability_router.py", REPO, tag="permcheck", member="ghost")
    check("ghost 跑 pytest 被拦", "[无权限]" in g1, g1.splitlines()[0] if g1 else "")
    check("ghost 跑训练被拦", "[无权限]" in g2, g2.splitlines()[0] if g2 else "")

    print("--- 5) 真实开发：白露跑 pytest ---")
    t0 = time.time()
    p = O.run_shell(f"{PY} -m pytest tests/test_architecture_qinglong.py -q", REPO,
                    tag="permcheck", member="bailu")
    ok = "passed" in p or "failed" in p
    check(f"pytest 真跑通（{round(time.time()-t0,1)}s）", ok, p[-260:] if not ok else p.splitlines()[1][:120])

    print("--- 6) 真实训练：砚舟起训练进程 ---")
    tr = O.run_train(f"{PY} experiments/train_capability_router.py", REPO, tag="permcheck", member="yanzhou")
    ok2 = "pid=" in tr and "运行中" in tr
    check("训练进程真起来了", ok2, tr[:300])
    print("    " + tr.replace("\n", "\n    ")[:900])

    ok_all = all(rows)
    print(f"\n共 {len(rows)} 项，通过 {sum(1 for x in rows if x)}")
    print("VERDICT:", "PASS" if ok_all else "FAIL")
    return 0 if ok_all else 1


if __name__ == "__main__":
    sys.exit(main())