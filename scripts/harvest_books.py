"""古登堡中文公版书采集（Project Gutenberg，公有领域，无需 key）。

作用：给自研超模补"长文本中文语料"。论文摘要只有几百字，长度分布和书不一样；
公版书能提供长段落、章节结构、书面语，正好补摘要语料缺的那一段。

来源与合规：
- 目录：https://www.gutenberg.org/browse/languages/zh（中文书列表）
- 正文：https://www.gutenberg.org/cache/epub/{id}/pg{id}.txt（Gutenberg 官方缓存）
- 这些书在美国属公有领域（Gutenberg 逐本标注），可自由使用；我们**只在本地留档训练**，
  每条记录保留 gutenberg_id / url / 许可字段，便于追溯，不二次分发原文。

用法：
    python scripts/harvest_books.py --limit 5            # 先试 5 本
    python scripts/harvest_books.py --limit 60 --per-book-chars 120000
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.academic_portal import HttpSession, PortalError  # noqa: E402

BROWSE_ZH = "https://www.gutenberg.org/browse/languages/zh"
TEXT_URLS = (
    "https://www.gutenberg.org/cache/epub/{id}/pg{id}.txt",
    "https://www.gutenberg.org/files/{id}/{id}-0.txt",
)
OUT_DEFAULT = "data/corpus_books/gutenberg_zh.jsonl"
_MIN_PASSAGE, _MAX_PASSAGE = 200, 900


def list_zh_ids(http: HttpSession, limit: int) -> list[int]:
    """从中文书目页取 ebook id（去重、保持目录顺序）。"""
    r = http.request(BROWSE_ZH)
    if r["status"] != 200:
        raise PortalError(f"中书目页抓取失败（status={r['status']}）")
    html = r["body"].decode("utf-8", "replace")
    ids: list[int] = []
    for m in re.finditer(r"/ebooks/(\d+)", html):
        eid = int(m.group(1))
        if eid not in ids:
            ids.append(eid)
    return ids[:limit] if limit > 0 else ids


def strip_gutenberg_boilerplate(text: str) -> str:
    """去掉 Gutenberg 头尾声明，只留正文。"""
    start = re.search(r"\*\*\*\s*START OF (THE|THIS) PROJECT GUTENBERG EBOOK.*?\*\*\*", text, re.I)
    if start:
        text = text[start.end():]
    end = re.search(r"\*\*\*\s*END OF (THE|THIS) PROJECT GUTENBERG EBOOK.*?\*\*\*", text, re.I)
    if end:
        text = text[:end.start()]
    return text.strip()


def split_passages(text: str, cap_chars: int) -> list[str]:
    """按句末标点切 200–900 字的段落；不看行宽，只看语义停顿。"""
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    text = text[:cap_chars]
    chunks, buf = [], ""
    for piece in re.split(r"(?<=[。！？；])", text):
        piece = piece.strip()
        if not piece:
            continue
        if len(buf) + len(piece) <= _MAX_PASSAGE:
            buf += piece
        else:
            if len(buf) >= _MIN_PASSAGE:
                chunks.append(buf)
            buf = piece[-_MAX_PASSAGE:]
    if len(buf) >= _MIN_PASSAGE:
        chunks.append(buf)
    return chunks


def fetch_text(http: HttpSession, eid: int) -> tuple[str, str]:
    last = ""
    for tpl in TEXT_URLS:
        url = tpl.format(id=eid)
        try:
            r = http.request(url)
        except Exception as e:  # 网络抖动换下一个地址
            last = f"{type(e).__name__}: {e}"
            continue
        if r["status"] != 200:
            last = f"status={r['status']}"
            continue
        return r["body"].decode("utf-8", "replace"), url
    raise PortalError(f"正文抓取失败（{last}）")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=20, help="最多取多少本（0=全部）")
    ap.add_argument("--per-book-chars", type=int, default=80000, help="每本最多取多少字符正文")
    ap.add_argument("--out", default=OUT_DEFAULT)
    ap.add_argument("--report", default="eval/reports/books_harvest.json")
    ap.add_argument("--sleep", type=float, default=1.5, help="每本间隔秒（Gutenberg 是公益站点，别打太快）")
    a = ap.parse_args()

    out = Path(a.out) if Path(a.out).is_absolute() else ROOT / a.out
    out.parent.mkdir(parents=True, exist_ok=True)
    done = set()
    if out.exists():
        for line in out.read_text(encoding="utf-8").splitlines():
            try:
                done.add(int(json.loads(line)["gutenberg_id"]))
            except Exception:
                continue

    http = HttpSession(timeout=45.0)
    ids = list_zh_ids(http, a.limit + len(done))
    print(f"[books] 中书目 {len(ids)} 本（已入库 {len(done)} 本）", flush=True)
    saved_books = saved_passages = skipped = 0
    per_book = []
    for eid in ids:
        if saved_books >= a.limit:
            break
        if eid in done:
            continue
        try:
            raw, url = fetch_text(http, eid)
        except Exception as e:
            print(f"[books] {eid} 失败：{type(e).__name__}: {str(e)[:70]}", flush=True)
            skipped += 1
            time.sleep(a.sleep)
            continue
        body = strip_gutenberg_boilerplate(raw)
        # 中文公版书里混着英文原著（目录按语言收录偶有串味），按汉字占比筛
        han = len(re.findall(r"[\u4e00-\u9fff]", body))
        if not body or han < 500 or han / max(1, len(body)) < 0.2:
            print(f"[books] {eid} 跳过：汉字 {han} 占比过低", flush=True)
            skipped += 1
            time.sleep(a.sleep)
            continue
        first_line = body.splitlines()[0].strip()[:80] if body.splitlines() else ""
        passages = split_passages(body, a.per_book_chars)
        if not passages:
            skipped += 1
            time.sleep(a.sleep)
            continue
        with out.open("a", encoding="utf-8") as fh:
            for i, p in enumerate(passages):
                fh.write(json.dumps({
                    "key": f"gutenberg:{eid}:{i}",
                    "gutenberg_id": eid,
                    "text": p,
                    "title": first_line,
                    "db": "Project Gutenberg",
                    "source": "gutenberg_zh",
                    "url": url,
                    "language": "zh",
                    "license": "public-domain",
                    "chars": len(p),
                    "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }, ensure_ascii=False) + "\n")
        done.add(eid)
        saved_books += 1
        saved_passages += len(passages)
        per_book.append({"id": eid, "passages": len(passages), "chars": sum(len(p) for p in passages)})
        print(f"[books] {eid} {len(passages)} 段 / {sum(len(p) for p in passages)} 字符", flush=True)
        time.sleep(a.sleep)

    rep = Path(a.report) if Path(a.report).is_absolute() else ROOT / a.report
    rep.parent.mkdir(parents=True, exist_ok=True)
    stats = {"books": saved_books, "passages": saved_passages, "skipped": skipped,
             "per_book": per_book, "out": str(out), "catalog": BROWSE_ZH,
             "license": "public-domain (Project Gutenberg)",
             "ran_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
    rep.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[books] 新增 {saved_books} 本 / {saved_passages} 段 → {out}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())