"""给全组 29 人下发一条规矩（走 autonomy.dm，留痕在收件箱与 journal）。

用法：
  python ops/notify_all.py docs/通报-语音识屏学术.md
  python ops/notify_all.py --text "一句话"
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import autonomy as A  # noqa: E402
import orchestrator as O  # noqa: E402


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 1
    if argv[0] == "--text":
        body = argv[1]
    else:
        body = Path(argv[0]).read_text(encoding="utf-8")
    sender = "mingshu"
    ok, fail = [], []
    for mid in O.MEMBERS:
        if mid == sender:
            continue
        try:
            A.dm(sender, mid, body)
            ok.append(mid)
        except Exception as exc:  # noqa: BLE001
            fail.append((mid, str(exc)[:80]))
    print(f"已下发 {len(ok)} 人；失败 {len(fail)}：{fail[:5]}")
    O.journal("broadcast_senses", n=len(ok), fail=len(fail), chars=len(body))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))