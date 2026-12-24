"""本地长期记忆索引（零成本、不联网）。

问题：旧 recall() 只是把整段文本数关键词次数，没有 IDF、不做中文切分，
命中的往往是"含字最多"而非"最相关"的段落；而且只扫 memory/*.md，
转录、journal、docs 都进不来。

做法：SQLite 持久化倒排索引。中文按二元切分（bigram），英文按词；
打分用 BM25 变体。索引是增量的：文件 mtime 没变就跳过。
"""

from __future__ import annotations

import math
import re
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS chunks(
    id INTEGER PRIMARY KEY,
    src TEXT NOT NULL,      -- 文件绝对路径
    kind TEXT NOT NULL,     -- memory / transcript / journal / doc
    ord INTEGER NOT NULL,   -- 文件内序号
    body TEXT NOT NULL,
    mtime REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS terms(
    term TEXT NOT NULL,
    chunk_id INTEGER NOT NULL,
    tf INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_terms ON terms(term);
CREATE INDEX IF NOT EXISTS idx_chunks_src ON chunks(src);
"""

CJK = re.compile(r"[\u4e00-\u9fff]")
WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{1,}")


def tokens(text: str) -> list[str]:
    """中文二元组 + 英数词，够用且不依赖分词库。"""
    out: list[str] = []
    for run in re.findall(r"[\u4e00-\u9fff]+", text or ""):
        if len(run) == 1:
            out.append(run)
        for i in range(len(run) - 1):
            out.append(run[i:i + 2])
    out.extend(w.lower() for w in WORD.findall(text or ""))
    return out


def _chunks(body: str, cap: int = 900) -> list[str]:
    """按空行/标题切块，单块不超过 cap 字。"""
    raw = re.split(r"\n(?=##\s)|\n\s*\n", body)
    out: list[str] = []
    for part in raw:
        part = part.strip()
        if not part:
            continue
        while len(part) > cap:
            out.append(part[:cap])
            part = part[cap:]
        if part:
            out.append(part)
    return out[:800]


class MemoryIndex:
    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(self.path))
        self.db.executescript(SCHEMA)

    # ---------- 建索引 ----------
    def add_file(self, path: str | Path, kind: str, force: bool = False) -> int:
        p = Path(path)
        if not p.is_file():
            return 0
        mt = p.stat().st_mtime
        cur = self.db.execute("SELECT mtime FROM chunks WHERE src=? LIMIT 1", (str(p),))
        row = cur.fetchone()
        if row and not force and abs(row[0] - mt) < 1e-6:
            return 0
        try:
            body = p.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return 0
        self.db.execute("DELETE FROM terms WHERE chunk_id IN (SELECT id FROM chunks WHERE src=?)", (str(p),))
        self.db.execute("DELETE FROM chunks WHERE src=?", (str(p),))
        n = 0
        for i, ch in enumerate(_chunks(body)):
            cur = self.db.execute(
                "INSERT INTO chunks(src,kind,ord,body,mtime) VALUES(?,?,?,?,?)",
                (str(p), kind, i, ch, mt),
            )
            cid = cur.lastrowid
            counts: dict[str, int] = {}
            for t in tokens(ch):
                counts[t] = counts.get(t, 0) + 1
            self.db.executemany(
                "INSERT INTO terms(term,chunk_id,tf) VALUES(?,?,?)",
                [(t, cid, tf) for t, tf in counts.items()],
            )
            n += 1
        return n

    def sync(self, roots: dict[str, list[str]]) -> dict:
        """roots: {kind: [glob 模式...]}，返回每种 kind 新增块数。"""
        stat: dict[str, int] = {}
        for kind, pats in roots.items():
            total = 0
            for pat in pats:
                for f in Path().glob(pat) if False else _glob(pat):
                    total += self.add_file(f, kind)
            stat[kind] = stat.get(kind, 0) + total
        self.db.commit()
        return stat

    # ---------- 检索 ----------
    def search(self, query: str, limit: int = 6, kinds: list[str] | None = None) -> list[dict]:
        qs = list(dict.fromkeys(tokens(query)))
        if not qs:
            return []
        total = self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0] or 1
        rows = self.db.execute(
            "SELECT t.term, t.chunk_id, t.tf FROM terms t WHERE t.term IN (%s)"
            % ",".join("?" * len(qs)), qs,
        ).fetchall()
        if not rows:
            return []
        # df / score
        df: dict[str, int] = {}
        per: dict[int, dict[str, int]] = {}
        for term, cid, tf in rows:
            df[term] = df.get(term, 0) + 1
            per.setdefault(cid, {})[term] = tf
        scored = []
        for cid, tfs in per.items():
            score = 0.0
            for term, tf in tfs.items():
                idf = math.log(1 + (total - df.get(term, 0) + 0.5) / (df.get(term, 0) + 0.5))
                score += idf * (tf * 2.2) / (tf + 1.2)
            scored.append((score, cid))
        scored.sort(reverse=True)
        out = []
        for score, cid in scored[: limit * 3]:
            src, kind, ordn, body = self.db.execute(
                "SELECT src,kind,ord,body FROM chunks WHERE id=?", (cid,)
            ).fetchone()
            if kinds and kind not in kinds:
                continue
            out.append({"score": round(score, 3), "src": src, "kind": kind,
                        "ord": ordn, "body": body})
            if len(out) >= limit:
                break
        return out

    def stats(self) -> dict:
        files = self.db.execute("SELECT COUNT(DISTINCT src) FROM chunks").fetchone()[0]
        chunks = self.db.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
        return {"files": files, "chunks": chunks}


def _glob(pat: str):
    """支持 ** 的相对/绝对 glob。"""
    p = Path(pat)
    if p.is_absolute():
        root, rel = Path(p.anchor), str(p)[len(p.anchor):]
        return root.glob(rel)
    return Path(".").glob(pat)


def search_text(db_path: str | Path, query: str, limit: int = 6) -> str:
    """给调度器用的文本输出。"""
    idx = MemoryIndex(db_path)
    hits = idx.search(query, limit=limit)
    if not hits:
        return f"### find {query}\n[本地索引无命中]"
    lines = [f"### find {query}（{len(hits)} 段）"]
    for h in hits:
        name = Path(h["src"]).name
        lines.append(f"- [{h['kind']}/{name}#{h['ord']}]（{h['score']}）"
                     + re.sub(r"\s+", " ", h["body"])[:300])
    return "\n".join(lines)