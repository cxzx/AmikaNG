# -*- coding: utf-8 -*-
"""T551 批量替换：把 team 下各模块的 journal()/_journal() 统一委托给 journal_io.append。

安全措施：
  1. 先备份到 team/_bak_t551/；
  2. 只替换「签名行 + 紧随其后、直到出现顶层语句前的函数体」；
  3. 替换后 py_compile 全部文件，失败的自动回滚该文件。
"""
import shutil
import subprocess
import sys
from pathlib import Path

TEAM = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team")
BAK = TEAM / "_bak_t551"
PY = sys.executable

TARGETS = [
    "orchestrator.py", "autonomy.py", "budget_review.py", "channel_health.py",
    "daily_lines.py", "egress_guard.py", "hr.py", "hr_duty.py", "idea_engine.py",
    "kaggle_daily.py", "mcy_wallet.py", "member_duty.py", "paper_pipeline.py",
    "proactive.py", "problem_meeting.py", "study_engine.py",
]

NEW_BODY = '''    """统一走 journal_io：加锁 + 单次 write，避免多进程并发写坏行（T551）。"""
    try:
        import journal_io

        journal_io.append(JOURNAL, event, **kw)
    except Exception:  # noqa: BLE001
        pass
'''


def find_func_span(lines, name):
    """返回 (start, end)：start 为 def 行下标，end 为函数体最后一行的下一行下标。"""
    start = None
    for i, ln in enumerate(lines):
        if ln.startswith(f"def {name}("):
            start = i
            break
    if start is None:
        return None
    j = start + 1
    while j < len(lines) and not lines[j].strip():
        j += 1  # 跳过 def 与 docstring 之间空行
    end = j
    while end < len(lines):
        ln = lines[end]
        if not ln.strip():
            break
        if not ln.startswith((" ", "\t")):
            break
        end += 1
    # 吃掉函数体后的空行（保留一个）
    return start, end


def patch(path: Path, name: str):
    text = path.read_text(encoding="utf-8")
    lines = text.split("\n")
    span = find_func_span(lines, name)
    if span is None:
        raise SystemExit(f"!! {path.name}: 没找到 def {name}(")
    start, end = span
    signature = lines[start]
    new_lines = lines[:start] + [signature] + NEW_BODY.rstrip("\n").split("\n") + lines[end:]
    path.write_text("\n".join(new_lines), encoding="utf-8")
    return signature


def main():
    BAK.mkdir(exist_ok=True)
    changed, failed = [], []
    for fname in TARGETS:
        p = TEAM / fname
        if not p.exists():
            print("skip missing", fname)
            continue
        shutil.copy2(p, BAK / fname)
        name = "_journal" if "def _journal(" in p.read_text(encoding="utf-8") else "journal"
        try:
            sig = patch(p, name)
        except SystemExit as exc:
            print(exc)
            failed.append(fname)
            continue
        r = subprocess.run([PY, "-m", "py_compile", str(p)], capture_output=True, text=True)
        if r.returncode != 0:
            shutil.copy2(BAK / fname, p)
            failed.append(fname)
            print("!! compile fail, rolled back:", fname, r.stderr.strip().splitlines()[-1:])
        else:
            changed.append((fname, name, sig.strip()))
    print("\nchanged:", len(changed))
    for c in changed:
        print("  ", c)
    print("failed:", failed)
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())