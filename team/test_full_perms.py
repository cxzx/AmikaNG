"""全职能权限自检：13 人 × 17 项职责权限，逐条用真实代码路径验证。

判定标准：
1) 每人在 roster 里有全部 17 项权限；
2) autonomy.can() 对每人 × 每权限都返回 True（这是所有动作最终查的那个函数）；
3) 动作解析层真能识别并放行：dispatch / hire / meet / spend / report / ci / release 等；
4) 命令层映射正确，带空格解释器路径也能过白名单；
5) 不存在的成员 ghost 仍被拦——下放不等于拆门；
6) 真跑一次 pytest（开发权）+ 真起一次训练（训练权）。
"""
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import autonomy as A  # noqa: E402
import orchestrator as O  # noqa: E402

# 沙箱自带 3.13 没装 pytest / numpy 也不兼容，跑测试与训练要用 Python311
PY311 = Path(r"C:\Users\Terry\AppData\Local\Programs\Python\Python311\python.exe")
PY = str(PY311) if PY311.is_file() else sys.executable
REPO = Path(O.CODE_ROOT)

FULL = ["code", "review", "git", "train", "deploy", "gui", "dispatch", "meet", "hire",
        "spend", "report", "github", "issue", "ci", "release", "kaggle", "colab"]

rows = []


def check(name, ok, note=""):
    rows.append(ok)
    print(("PASS " if ok else "FAIL ") + name + (("  <- " + str(note)[:240]) if note else ""))


def main():
    roster = json.loads((HERE / "roster.json").read_text(encoding="utf-8"))
    members = [m["id"] for m in roster["members"]]

    print("--- 1) 每人 17/17 ---")
    bad = []
    for m in roster["members"]:
        miss = [p for p in FULL if p not in (m.get("perms") or [])]
        if miss:
            bad.append((m["id"], miss))
    check(f"{len(members)} 人全含 17 项", not bad, bad)

    print("--- 2) autonomy.can() 全员 × 全权限 ---")
    fails = [(mid, p) for mid in members for p in FULL if not A.can(mid, p)]
    check(f"{len(members)}×{len(FULL)} = {len(members)*len(FULL)} 组合全放行", not fails, fails[:10])

    print("--- 3) 动作层：职能动作解析 ---")
    acts = [
        ("[[task:自检占位|owner=bailu|text|detail=权限自检]]", "dispatch", "派单"),
        ("[[dm:bailu|权限自检消息]]", "meet", "私信"),
        ("[[meet:权限自检会|bailu,yanzhou]]", "meet", "开会"),
        ("[[commit:权限自检]]", "git", "入库"),
        ("[[review:APPROVE]]", "review", "评审"),
    ]
    for text, perm, label in acts:
        got = [t for t, _ in A.parse_actions(text)]
        check(f"{label}：动作被识别且有 {perm} 权",
              bool(got) and A.can(members[0], perm), f"parsed={got}")

    # 招聘不是独立标签：改派/新建他人任务时才查 hire|dispatch
    no_hire = [m for m in members if not (A.can(m, "dispatch") or A.can(m, "hire"))]
    check("建/改派他人任务：全员都有 dispatch 或 hire", not no_hire, no_hire)
    no_spend = [m for m in members if not A.can(m, "spend")]
    check("预算/付费动作：全员都有 spend", not no_spend, no_spend)
    no_rep = [m for m in members if not A.can(m, "report")]
    check("汇报动作：全员都有 report", not no_rep, no_rep)

    print("--- 4) 命令层：白名单 + 映射 + 带空格路径 ---")
    py_abs = str(PY)
    cases = [
        (f'"{py_abs}" -m pytest tests -q', "code"),
        (f'"{py_abs}" experiments/train_capability_router.py', "train"),
        ("git status --short", "read"),
        ("git commit -m x", "git"),
    ]
    for cmd, want in cases:
        low = cmd.lower()
        first = O._norm_first(low)
        got = O._perm_for_cmd(first, low)
        ok = got == want and any(first.startswith(a) for a in O.SHELL_ALLOW)
        check(f"白名单+映射 {cmd[:44]}... → {got}", ok, f"want={want} first={first}")

    print("--- 5) 拆门检查：ghost 仍被拦 ---")
    g1 = O.run_shell("pytest tests -q", REPO, tag="permcheck", member="ghost")
    g2 = O.run_train("python experiments/train_capability_router.py", REPO, tag="permcheck", member="ghost")
    check("ghost 开发权被拦", "[无权限]" in g1 or "[拒绝]" in g1, g1.splitlines()[0])
    check("ghost 训练权被拦", "[无权限]" in g2 or "[拒绝]" in g2, g2.splitlines()[0])

    print("--- 6) 真跑：白露 pytest（开发权）---")
    t0 = time.time()
    p = O.run_shell(f'"{py_abs}" -m pytest tests/test_architecture_qinglong.py -q', REPO,
                    tag="permcheck", member="bailu")
    ok = ("passed" in p) or ("failed" in p)
    check(f"pytest 真跑（{round(time.time()-t0,1)}s）", ok, p[-300:])

    print("--- 7) 真跑：砚舟起训练（训练权）---")
    tr = O.run_train(f'"{py_abs}" experiments/train_capability_router.py', REPO,
                     tag="permcheck", member="yanzhou")
    ok2 = "pid=" in tr
    check("训练进程起得来", ok2, tr[:280])
    print("    " + tr.replace("\n", "\n    ")[:800])

    print(f"\n共 {len(rows)} 项，通过 {sum(1 for x in rows if x)}")
    print("VERDICT:", "PASS" if all(rows) else "FAIL")
    return 0 if all(rows) else 1


if __name__ == "__main__":
    sys.exit(main())