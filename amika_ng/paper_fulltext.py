"""论文正文级自研采集与训练问答（clean-room，只抓公开开放获取全文）。

诚实边界（与门户/CNKI 风控的关系）：
- 只下载**公开开放获取（Open Access）**全文 PDF：arXiv PDF、OpenAlex 给出的 OA PDF 链接、记录自带的直链 .pdf；
- 不触碰 CNKI/门户的签名下载接口（/doDownload 的 ddata 签名与 TrackRisk 风控令牌），不伪造、不绕过、不逆向签名算法；
- 没有 OA 替代的中文记录直接跳过并在统计里记 `no_oa_fulltext`，不做任何降级绕过。
流程：记录 → 全文候选 URL → 下载 PDF（仅 PDF、限大小）→ 抽文本（pypdf 优先，缺失时用内置最小解析器）
     → 分段 → 生成正文级训练问答（摘要问答 + 段落续写）→ 写 <store>/paper_corpus/fulltext_pairs.jsonl
     → 自研训练主入口（train.collect_train_pairs）与 training_data 自动并入。
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sys
import zlib
from pathlib import Path

from .academic_portal import (
    ARXIV_API,
    OPENALEX_API,
    AcademicPortal,
    HttpSession,
    PortalError,
    arxiv_search,
    crossref_search,
    default_qa_out,
    openalex_search,
)

MAX_PDF_BYTES = 30 * 1024 * 1024
_ARXIV_ABS_RE = re.compile(r"arxiv\.org/(?:abs|pdf)/([^\s?#]+?)(?:\.pdf)?(?:[?#].*)?$", re.I)
_ARXIV_DOI_RE = re.compile(r"^10\.48550/arxiv\.(.+)$", re.I)
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>]+")


# ---------------------------------------------------------------- PDF 文本抽取
def _clean_text(t: str) -> str:
    t = (t or "").replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    t = re.sub(r"[ \t\u00a0]+", " ", t)
    t = re.sub(r" ?\n ?", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _decode_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == 0x5C and i + 1 < n:  # backslash
            nx = raw[i + 1]
            table = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12,
                     ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nx in table:
                out.append(table[nx]); i += 2; continue
            if 48 <= nx <= 55:  # octal
                oct_digits = raw[i + 1:i + 4]
                m = re.match(rb"[0-7]{1,3}", oct_digits)
                if m:
                    out.append(int(m.group(0), 8) & 0xFF); i += 1 + len(m.group(0)); continue
            i += 1; continue
        out.append(c); i += 1
    try:
        return out.decode("utf-8")
    except UnicodeDecodeError:
        return out.decode("latin-1", "ignore")


def _streams(data: bytes):
    """产出 PDF 内所有（尽量解压后的）流内容。"""
    for m in re.finditer(rb"stream\r?\n", data):
        start = m.end()
        end = data.find(b"endstream", start)
        if end < 0:
            continue
        raw = data[start:end]
        if raw.endswith(b"\r\n"):
            raw = raw[:-2]
        elif raw.endswith(b"\n") or raw.endswith(b"\r"):
            raw = raw[:-1]
        if b"FlateDecode" in data[max(0, m.start() - 400):m.start()]:
            try:
                yield zlib.decompress(raw)
                continue
            except zlib.error:
                try:
                    yield zlib.decompressobj().decompress(raw)
                    continue
                except zlib.error:
                    pass
        yield raw


_TOKEN_RE = re.compile(rb"\((?:\\.|[^\\()])*\)|<[0-9A-Fa-f\s]+>|T[JjdD*]|'|\"")


def _builtin_pdf_text(data: bytes) -> str:
    """最小内置 PDF 文本解析器（stdlib）：支持 FlateDecode、Tj/TJ/'/" 文本串。

    只对“简单字体/英文类”PDF 可靠；中文 CID 字体需要 ToUnicode CMap，这里不做（交给 pypdf）。
    """
    parts: list[str] = []
    for st in _streams(data):
        if b"BT" not in st and b"Tj" not in st and b"TJ" not in st:
            continue
        buf: list[str] = []
        for m in _TOKEN_RE.finditer(st):
            tok = m.group(0)
            if tok.startswith(b"("):
                buf.append(_decode_pdf_literal(tok[1:-1]))
            elif tok.startswith(b"<") and not tok.startswith(b"<<"):
                hexs = re.sub(rb"\s+", b"", tok[1:-1])
                if len(hexs) % 2:
                    hexs += b"0"
                try:
                    b = bytes.fromhex(hexs.decode("ascii"))
                    buf.append(b.decode("latin-1", "ignore"))
                except ValueError:
                    pass
            elif tok in (b"Td", b"TD", b"T*", b"'", b'"'):
                buf.append("\n")
        txt = "".join(buf).strip()
        if txt:
            parts.append(txt)
    return _clean_text("\n\n".join(parts))


def extract_pdf_text(data: bytes) -> str:
    """PDF 字节 → 文本：优先 pypdf（环境里有就用），失败/缺失时退回内置最小解析器。"""
    if not data or not data.lstrip()[:5].startswith(b"%PDF"):
        return ""
    try:
        from pypdf import PdfReader  # type: ignore
        rdr = PdfReader(io.BytesIO(data))
        chunks = []
        for pg in rdr.pages[:100]:
            try:
                chunks.append(pg.extract_text() or "")
            except Exception:
                continue
        txt = _clean_text("\n".join(chunks))
        if txt:
            return txt
    except Exception:
        pass
    return _builtin_pdf_text(data)


# ---------------------------------------------------------------- 全文候选 URL（仅开放获取）
def _doi_of(record: dict) -> str:
    doi = str(record.get("doi") or "").strip()
    if doi:
        return doi
    link = str(record.get("link") or "").strip()
    m = _DOI_RE.search(link)
    return m.group(0).rstrip(".,;)") if m else ""


def _openalex_oa_pdf(doi: str, http: HttpSession) -> list[str]:
    """用 OpenAlex 查 DOI 的开放获取 PDF 链接（公开 API，无需卡密）。"""
    out: list[str] = []
    doi = (doi or "").strip()
    if not doi:
        return out
    url = OPENALEX_API + "/https://doi.org/" + doi
    try:
        r = http.request(url, headers={"Accept": "application/json"})
        if r["status"] != 200:
            return out
        w = json.loads(r["body"].decode("utf-8", "replace"))
    except Exception:
        return out
    oa = w.get("open_access") or {}
    locs = [w.get("best_oa_location") or {}, w.get("primary_location") or {}] + list(w.get("locations") or [])
    for loc in locs:
        if not isinstance(loc, dict):
            continue
        pu = str(loc.get("pdf_url") or "").strip()
        if pu and pu not in out:
            out.append(pu)
    oau = str(oa.get("oa_url") or "").strip()
    if oau and oau not in out and oau.lower().endswith(".pdf"):
        out.append(oau)
    return out


def fulltext_candidates(record: dict, http: HttpSession | None = None) -> list[str]:
    """记录的开放获取全文候选 URL（顺序：显式 pdf_url → 直链/arXiv → DOI 的 OpenAlex OA）。"""
    out: list[str] = []

    def add(u: str):
        u = (u or "").strip()
        if u.lower().startswith(("http://", "https://")) and u not in out:
            out.append(u)

    add(record.get("pdf_url") or "")
    link = str(record.get("link") or "").strip()
    if link:
        base = link.split("?")[0].split("#")[0]
        if base.lower().endswith(".pdf"):
            add(link)
        m = _ARXIV_ABS_RE.search(link)
        if m:
            aid = m.group(1)
            if aid.lower().endswith(".pdf"):
                aid = aid[:-4]
            add("https://arxiv.org/pdf/" + aid)
    doi = _doi_of(record)
    m2 = _ARXIV_DOI_RE.match(doi.replace("https://doi.org/", "").strip())
    if m2:
        add("https://arxiv.org/pdf/" + m2.group(1))
    if "arxiv" in str(record.get("db") or "").lower() or str(record.get("source") or "") == "arXiv":
        m3 = re.search(r"(\d{4}\.\d{4,5}(?:v\d+)?)", link or str(record.get("title") or ""))
        if m3:
            add("https://arxiv.org/pdf/" + m3.group(1))
    if doi and not m2:
        add_all = _openalex_oa_pdf(doi.replace("https://doi.org/", ""), http or HttpSession(timeout=25.0))
        for u in add_all:
            add(u)
    return out


def fetch_pdf(url: str, http: HttpSession | None = None, max_bytes: int = MAX_PDF_BYTES) -> dict:
    """下载 PDF（仅 http/https、仅 %PDF 开头、限大小）。"""
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return {"ok": False, "url": url, "error": "仅支持 http/https 链接"}
    http = http or HttpSession(timeout=40.0)
    try:
        r = http.request(url, headers={"Accept": "application/pdf,*/*;q=0.8"})
    except Exception as e:
        return {"ok": False, "url": url, "error": f"{type(e).__name__}: {e}"}
    body = r.get("body") or b""
    if r.get("status") != 200:
        return {"ok": False, "url": r.get("url", url), "status": r.get("status"), "error": f"HTTP {r.get('status')}"}
    if not body.lstrip()[:5].startswith(b"%PDF"):
        return {"ok": False, "url": r.get("url", url), "error": "返回的不是 PDF（可能是 HTML 落地页/拦截页）"}
    if len(body) > max_bytes:
        return {"ok": False, "url": r.get("url", url), "error": f"PDF 超过大小上限（{len(body)} > {max_bytes}）"}
    return {"ok": True, "url": r.get("url", url), "bytes": body, "size": len(body)}


def fetch_fulltext(record: dict, http: HttpSession | None = None, max_bytes: int = MAX_PDF_BYTES) -> dict:
    """按候选顺序抓取开放获取全文并抽文本。"""
    http = http or HttpSession(timeout=40.0)
    errors: list[str] = []
    for u in fulltext_candidates(record, http):
        r = fetch_pdf(u, http=http, max_bytes=max_bytes)
        if not r.get("ok"):
            errors.append(f"{u}: {r.get('error')}")
            continue
        txt = extract_pdf_text(r["bytes"])
        if len(txt) < 200:
            errors.append(f"{u}: 抽取文本过短（{len(txt)} 字）")
            continue
        return {"ok": True, "url": r["url"], "text": txt, "chars": len(txt), "size": r["size"], "errors": errors}
    return {"ok": False, "errors": errors}


# ---------------------------------------------------------------- 正文 → 训练问答
_SENT_END = re.compile(r"(?<=[。！？!?；;.)）])\s*")
_ABSTRACT_RE = re.compile(r"(?im)^\s*(?:abstract|摘\s*要)\s*[:：\-—]?\s*")
_ABSTRACT_END_RE = re.compile(r"(?im)^\s*(?:1[\.\s、]+\s*)?(?:introduction|keywords?|引\s*言|关键词|1\s+引)\b")


def chunk_text(text: str, min_chars: int = 160, max_chars: int = 700) -> list[str]:
    """按段落/句子把正文切成 min_chars~max_chars 的片段。"""
    text = _clean_text(text)
    raw_paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    paras: list[str] = []
    cur = ""
    for p in raw_paras:
        if len(p) < 4:  # 页码/符号等碎片
            continue
        if cur and len(cur) + len(p) + 1 <= max_chars:
            cur = (cur + " " + p).strip()
        else:
            if cur:
                paras.append(cur)
            cur = p if len(p) <= max_chars else ""
            if len(p) > max_chars:
                # 长段落按句子切
                sents = [s for s in _SENT_END.split(p) if s.strip()]
                buf = ""
                for s in sents:
                    if buf and len(buf) + len(s) > max_chars:
                        paras.append(buf.strip()); buf = ""
                    buf += s
                if buf.strip():
                    paras.append(buf.strip())
    if cur:
        paras.append(cur)
    # 合并过短的段落
    out: list[str] = []
    acc = ""
    for p in paras:
        acc = (acc + " " + p).strip() if acc else p
        if len(acc) >= min_chars:
            out.append(acc); acc = ""
    if acc:
        if out and len(acc) < 40:
            out[-1] = out[-1] + " " + acc
        else:
            out.append(acc)
    return out


def _extract_abstract(text: str, limit: int = 700) -> str:
    m = _ABSTRACT_RE.search(text)
    if not m:
        return ""
    tail = text[m.end():]
    end = _ABSTRACT_END_RE.search(tail)
    seg = tail[: end.start()] if end else tail[:limit]
    seg = re.sub(r"\s+", " ", seg).strip()
    return seg[:limit] if len(seg) >= 80 else ""


def fulltext_to_qa(text: str, meta: dict, *, max_pairs: int = 30) -> list[dict]:
    """正文文本 → 训练问答：1 条摘要问答 + 若干段落续写对（user=片段前半，assistant=后半）。"""
    text = _clean_text(text)
    title = str(meta.get("title") or "该论文").strip() or "该论文"
    link = str(meta.get("link") or "").strip()
    qa: list[dict] = []
    abs_txt = _extract_abstract(text)
    if abs_txt:
        qa.append({"user": f"论文《{title}》的摘要说了什么？", "assistant": abs_txt,
                   "source": "paper_fulltext", "title": title, "link": link, "kind": "abstract"})
    idx = 0
    for ch in chunk_text(text):
        if len(qa) - (1 if abs_txt else 0) >= max_pairs:
            break
        if len(ch) < 120:
            continue
        mid = len(ch) // 2
        cut = mid
        # 在中点附近找句子边界
        for m in list(_SENT_END.finditer(ch, max(40, mid - 90), min(len(ch) - 40, mid + 90))):
            cut = m.end(); break
        head, tail = ch[:cut].strip(), ch[cut:].strip()
        if len(head) < 40 or len(tail) < 40:
            continue
        idx += 1
        qa.append({"user": f"请根据论文《{title}》的正文续写：{head}",
                   "assistant": tail, "source": "paper_fulltext", "title": title, "link": link,
                   "kind": "continuation", "chunk": idx})
    return qa


# ---------------------------------------------------------------- 落盘与批量采集
def default_fulltext_dir() -> Path:
    env = os.environ.get("AMIKA_PORTAL_FULLTEXT_DIR", "").strip()
    return Path(env).expanduser() if env else Path.home() / ".amika" / "portal_corpus" / "fulltext"


def default_fulltext_qa_out() -> Path:
    """正文级训练对默认落点：与 paper_pairs.jsonl 同目录（<store>/paper_corpus/fulltext_pairs.jsonl）。"""
    env = os.environ.get("AMIKA_FULLTEXT_QA_OUT", "").strip()
    if env:
        return Path(env).expanduser()
    return default_qa_out().parent / "fulltext_pairs.jsonl"


def load_records_jsonl(path) -> list[dict]:
    p = Path(path)
    recs: list[dict] = []
    if not p.is_file():
        return recs
    for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rec = json.loads(ln)
        except ValueError:
            continue
        if isinstance(rec, dict) and rec.get("title"):
            recs.append(rec)
    return recs


def harvest_fulltext(records: list[dict], *, out_dir=None, pairs_out=None, max_papers: int = 5,
                     http: HttpSession | None = None, max_pairs_per_paper: int = 30,
                     max_bytes: int = MAX_PDF_BYTES) -> dict:
    """对记录列表抓开放获取全文 → 存 txt → 生成正文级训练问答 → 去重写入 fulltext_pairs.jsonl。"""
    out_dir = Path(out_dir) if out_dir else default_fulltext_dir()
    out_dir.mkdir(parents=True, exist_ok=True)
    pairs_out = Path(pairs_out) if pairs_out else default_fulltext_qa_out()
    pairs_out.parent.mkdir(parents=True, exist_ok=True)
    http = http or HttpSession(timeout=40.0)
    existing: list[dict] = []
    seen = set()
    if pairs_out.is_file():
        for ln in pairs_out.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                it = json.loads(ln)
            except ValueError:
                continue
            if isinstance(it, dict) and it.get("user") and it.get("assistant"):
                k = (it["user"], it["assistant"])
                if k not in seen:
                    seen.add(k); existing.append(it)
    stats = {"considered": 0, "attempted": 0, "downloaded": 0, "failed": 0, "skipped": 0,
             "chars": 0, "pairs": 0, "txt_dir": str(out_dir), "pairs_out": str(pairs_out),
             "errors": [], "papers": []}
    tried_titles: set[str] = set()
    added_pairs: list[dict] = []
    for rec in records or []:
        if stats["attempted"] >= max(0, int(max_papers)):
            break
        if not isinstance(rec, dict):
            continue
        title = str(rec.get("title") or "").strip()
        if not title or title in tried_titles:
            continue
        tried_titles.add(title)
        stats["considered"] += 1
        cands = fulltext_candidates(rec, http)
        if not cands:
            stats["skipped"] += 1
            stats["papers"].append({"title": title, "status": "skipped", "reason": "no_oa_fulltext"})
            continue
        stats["attempted"] += 1
        res = fetch_fulltext(rec, http=http, max_bytes=max_bytes)
        if not res.get("ok"):
            stats["failed"] += 1
            for e in res.get("errors") or []:
                stats["errors"].append(f"{title}: {e}")
            stats["papers"].append({"title": title, "status": "failed", "errors": res.get("errors") or []})
            continue
        key = hashlib.sha1(title.encode("utf-8")).hexdigest()[:12]
        txt_path = out_dir / f"{key}.txt"
        txt_path.write_text(res["text"], encoding="utf-8", newline="\n")
        qa = fulltext_to_qa(res["text"], rec, max_pairs=max_pairs_per_paper)
        new_pairs = 0
        for it in qa:
            k = (it["user"], it["assistant"])
            if k in seen:
                continue
            seen.add(k); added_pairs.append(it); new_pairs += 1
        stats["downloaded"] += 1
        stats["chars"] += int(res.get("chars") or 0)
        stats["papers"].append({"title": title, "status": "ok", "url": res.get("url"), "chars": res["chars"],
                                "pairs": new_pairs, "txt": str(txt_path)})
    if added_pairs:
        with pairs_out.open("w", encoding="utf-8", newline="\n") as fh:
            for it in existing + added_pairs:
                fh.write(json.dumps(it, ensure_ascii=False) + "\n")
    stats["pairs"] = len(added_pairs)
    return stats


def run_fulltext_cli(args) -> int:
    """`amika portal --fulltext ...`：对 --corpus 或本次检索结果做正文级采集。"""
    query = " ".join(getattr(args, "query", None) or []).strip()
    corpus_arg = getattr(args, "corpus", None)
    records: list[dict] = []
    if corpus_arg and Path(corpus_arg).is_file():
        records = load_records_jsonl(corpus_arg)
    elif query:
        source = (getattr(args, "source", None) or "auto").lower()
        page, size = int(getattr(args, "page", 1) or 1), int(getattr(args, "size", 20) or 20)
        try:
            if source == "openalex":
                data = openalex_search(query, page=page, size=size)
            elif source == "crossref":
                data = crossref_search(query, page=page, size=size)
            elif source == "arxiv":
                data = arxiv_search(query, page=page, size=size)
            else:
                with AcademicPortal(base_url=getattr(args, "base", None)) as portal:
                    data = portal.search(query, page=page, size=size, allow_fallback=True,
                                         offline=bool(getattr(args, "offline", False)))
            records = [dict(r, query=query) for r in (data.get("results") or [])]
        except Exception as e:
            print(f"学术门户：{type(e).__name__}: {e}", file=sys.stderr)
            return 1
    if not records:
        print("用法：amika portal --fulltext [<检索词> | --corpus 语料.jsonl] [--max-papers N] "
              "[--fulltext-dir 目录] [--fulltext-out 问答.jsonl]")
        return 2
    stats = harvest_fulltext(records, out_dir=getattr(args, "fulltext_dir", None),
                             pairs_out=getattr(args, "fulltext_out", None),
                             max_papers=int(getattr(args, "max_papers", None) or 3))
    if getattr(args, "json", False):
        print(json.dumps(stats, ensure_ascii=False, indent=2))
    else:
        print(f"正文级采集：尝试 {stats['attempted']} 篇（跳过无 OA {stats['skipped']}），成功 {stats['downloaded']} 篇"
              f" / 失败 {stats['failed']}，抽取 {stats['chars']} 字，新增训练问答 {stats['pairs']} 条 → {stats['pairs_out']}")
        for p in stats["papers"]:
            if p["status"] == "ok":
                print(f"  ✓ {p['title'][:48]} | {p['chars']} 字 | +{p['pairs']} 对 | {p.get('url','')[:70]}")
            elif p["status"] == "skipped":
                print(f"  - 跳过（无开放获取全文）：{p['title'][:48]}")
            else:
                print(f"  ✗ 失败：{p['title'][:48]} | {(p.get('errors') or [''])[-1][:90]}")
    return 0 if stats["downloaded"] > 0 else 1