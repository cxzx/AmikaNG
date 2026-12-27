"""清洗自研超模语料：去掉助手（龙女）话术串味，并并入自造语料。

背景：早期训练把龙女助手的人设句子（"我是艾米卡，住在你桌面上的小龙女"）混进了超模语料，
导致超模自报助手身份。超模是模型本体，不该带任何助手人设，所以这一步按**行级过滤**清掉，
再做一次备份，原有内容不删文件、只剔除命中项。

用法：
    python scripts/clean_self_corpus.py --store data/supermodel            # 预演（只统计）
    python scripts/clean_self_corpus.py --store data/supermodel --apply    # 实际清理并并入自造语料
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from amika_ng.selfmodel import selfmade_corpus  # noqa: E402

# 助手人设痕迹：命中即从超模语料里剔除
ASSISTANT_MARKS = ("龙女", "小龙女", "艾米卡", "桌面助手", "桌宠", "数字人身体", "AmikaNG 超模型驱动")


def iter_rows(path: Path):
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except Exception:
            continue
        if isinstance(row, dict):
            yield row


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--store", default="data/supermodel")
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args(argv)
    store = Path(args.store)
    conv = store / "conversations.jsonl"
    rows = list(iter_rows(conv))
    keep, dropped = [], []
    for row in rows:
        text = f"{row.get('user', '')} {row.get('assistant', '')}"
        (dropped if any(m in text for m in ASSISTANT_MARKS) else keep).append(row)
    have = {(str(r.get("user")), str(r.get("assistant"))) for r in keep}
    added = [r for r in selfmade_corpus.as_conversations() if (r["user"], r["assistant"]) not in have]
    print(f"原始 {len(rows)} 行 | 命中助手人设剔除 {len(dropped)} 行 | 保留 {len(keep)} 行 | 新增自造 {len(added)} 行")
    if dropped[:3]:
        print("剔除样例：", json.dumps(dropped[0], ensure_ascii=False)[:160])
    if not args.apply:
        print("（预演模式，未写盘；加 --apply 生效）")
        return 0
    if conv.is_file():
        backup = store / f"conversations.backup-{time.strftime('%Y%m%d-%H%M%S')}.jsonl"
        backup.write_bytes(conv.read_bytes())
        print("已备份：", backup)
    merged = keep + added
    conv.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in merged) + "\n", encoding="utf-8")
    print(f"写回 {len(merged)} 行 → {conv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())