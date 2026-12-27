"""上下文装配的硬断言（不是"看起来更短"，是预算/原文/可回读）。"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import context as C  # noqa: E402

OK, BAD = [], []


def check(name: str, cond: bool, note: str = "") -> None:
    (OK if cond else BAD).append(f"{name} {note}")
    print(("PASS " if cond else "FAIL ") + name + (" " + note if note else ""))


def main() -> int:
    task = "把检索召回拆成隔离子调用，给出文件级改造点：" + "任务正文。" * 40
    att = "\n".join(f"=== 文件：docs/f{i}.md ===\n" + "附件正文。" * 500 for i in range(6))
    persona = ["【当前情绪】" + "急。" * 300, "【来历】" + "1991。" * 300]
    mem = "【你最近的记忆】\n" + "\n## ".join("第%d条：改了 board 与检索" % i for i in range(8))

    out = C.assemble(task, att, persona, mem)
    check("总预算 ≤4500", len(out) <= 4500, f"({len(out)})")
    check("L1 任务原文完整", task in out)
    check("五段顺序 L0→L4", out.index("【L0") < out.index("【L1") < out.index("【L2")
          < out.index("【L3") < out.index("【L4"))
    check("附件只留首部(不全量)", out.count("附件正文") < att.count("附件正文"))
    check("记忆至多 3 条", out.count("\n## ") <= 3, f"({out.count(chr(10) + '## ')})")
    check("附件只展开 4 份", "另有 2 份附件未展开" in out)
    check("人设封顶", "人设细节省略" in out)

    long_tool = "工具输出。" * 2000
    frag = C.offload("grep_result", long_tool, keep=600)
    import re as _re
    m = _re.search(r"D:\\AmikaNG\\artifacts\\ctx\\[^\s，）]+\.md", frag)
    check("工具结果卸载留指针", bool(m), m.group(0) if m else "")
    check("卸载文件可回读", bool(m) and Path(m.group(0)).read_text(encoding="utf-8") == long_tool)
    check("短结果不卸载", C.offload("tiny", "abc") == "abc")

    st = C.stats(task, att, persona, mem)
    check("改后明显变短", st["new"] < st["old"] * 0.5, f"({st['old']}→{st['new']}, 省{st['saved_pct']}%)")
    check("任务占比上升", st["task_share_new"] > st["task_share_old"], f"({st['task_share_old']}%→{st['task_share_new']}%)")

    print(f"\n{len(OK)} pass / {len(BAD)} fail")
    return 1 if BAD else 0


if __name__ == "__main__":
    raise SystemExit(main())