"""把"能检索"变成"进训练"：按主题抓题录+摘要，落成可被训练直接吃的语料。

为什么单独一个脚本：
- `academic_portal` 只负责"检索"，`literature_auth` 只负责"按账号取数"，两者都不落地；
  训练只认 `{"text": ...}` 的 JSONL。中间这一段原来缺着，等于"能查不能用"。
- 每条都带来源与许可：`source`（哪个库）、`url`（原文/DOI/PMC 链接）、`query`（检索词）、
  `fetched_at`（时间）、`license`（PMC OA 才标 CC/开放获取，其余标 metadata-only）。
- 只存**标题 + 摘要**，不存全文、不存 PDF；同一篇按 DOI/PMID/标题指纹去重，跨主题只留一条。

用法：
    python scripts/harvest_literature.py --topics-file data/lit_topics.txt --per-topic 40 \
        --out data/corpus_lit/abstracts.jsonl
    python scripts/harvest_literature.py --topics 多模态大模型,持续学习 --per-topic 20
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.academic_portal import (arxiv_search, crossref_search,  # noqa: E402
                                      europepmc_search, oa_html_text, openalex_search,
                                      pmc_fulltext, pubmed_search, unpaywall_oa)

# 默认主题：覆盖《从零开始写大模型》与《多模态大模型》两本书的落点 + 医学/Agent
DEFAULT_TOPICS = [
    "multimodal large language model medical imaging",
    "continual learning catastrophic forgetting",
    "curriculum learning language model pretraining",
    "retrieval augmented generation knowledge grounding",
    "large language model agent tool use",
    "knowledge distillation small language model",
    "quantization low-bit large language model inference",
    "grouped query attention inference efficiency",
    "medical report generation vision language",
    "Chinese biomedical text mining",
]

MIN_TEXT = 120          # 太短的摘要进训练等于噪声
CALL_GAP = 1.0          # 源之间停一下，别把公共额度打穿
SOURCES = (
    ("europepmc", europepmc_search),
    ("pubmed", pubmed_search),
    ("openalex", openalex_search),
    ("crossref", crossref_search),
    ("arxiv", arxiv_search),
)


def norm_key(row: dict) -> str:
    """去重指纹：DOI > PMID/PMCID > 期刊+标题。"""
    doi = (row.get("doi") or "").strip().lower()
    if doi:
        return "doi:" + doi
    for k in ("pmid", "pmcid"):
        if row.get(k):
            return f"{k}:" + str(row[k]).lower()
    title = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", (row.get("title") or "").lower())
    return "title:" + hashlib.sha1(title.encode("utf-8")).hexdigest()[:16]


def as_text(row: dict) -> str:
    title = (row.get("title") or "").strip()
    abstract = (row.get("abstract") or "").strip()
    if not abstract or len(abstract) < MIN_TEXT:
        return ""
    return f"{title}。{abstract}" if title and not title.endswith(("。", ".")) else f"{title}{abstract}"


def existing_keys(path: Path) -> set[str]:
    keys: set[str] = set()
    if not path.exists():
        return keys
    with path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("key"):
                keys.add(row["key"])
    return keys


def harvest(topics: list[str], per_topic: int, out: Path, *, sleep_s: float = CALL_GAP) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = existing_keys(out)
    added = kept = skipped = 0
    per_source: dict[str, int] = {}
    written: list[dict] = []
    with out.open("a", encoding="utf-8") as fh:
        for topic in topics:
            got = 0
            for name, fn in SOURCES:
                if got >= per_topic:
                    break
                try:
                    res = fn(topic, size=min(25, per_topic))
                except Exception as e:  # 单个源限流/网络抖动：换下一个源，不编数据
                    print(f"[lit] {name} 失败：{type(e).__name__}: {str(e)[:90]}", flush=True)
                    time.sleep(sleep_s)
                    continue
                for row in res.get("results") or []:
                    if got >= per_topic:
                        break
                    text = as_text(row)
                    if not text:
                        skipped += 1
                        continue
                    key = norm_key(row)
                    if key in seen:
                        continue
                    seen.add(key)
                    rec = {
                        "key": key,
                        "text": text,
                        "title": row.get("title") or "",
                        "db": row.get("db") or name,
                        "source": name,
                        "url": row.get("link") or "",
                        "date": row.get("date") or "",
                        "query": topic,
                        "doi": (row.get("doi") or "").strip(),
                        "license": ("open-access" if row.get("open_access") else "metadata-only"),
                        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                    }
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written.append(rec)
                    added += 1
                    kept += 1
                    got += 1
                    per_source[name] = per_source.get(name, 0) + 1
                fh.flush()
                time.sleep(sleep_s)
            print(f"[lit] 「{topic}」新增 {got} 条", flush=True)
    return {"topics": len(topics), "added": added, "skipped_short": skipped,
            "per_source": per_source, "out": str(out), "total_lines": len(seen),
            "records": written}


def harvest_fulltext(rows: list[dict], out: Path, cap: int, *, sleep_s: float = 0.4,
                     use_pmc: bool = True, use_unpaywall: bool = True) -> dict:
    """补开放获取全文：先走 PMC（CC 许可 JATS），再走 Unpaywall 找机构库/预印本的 OA 落地页。

    只存有许可或明确 OA 的正文；PDF 不解析（不引第三方库），只登记 url。
    """
    if cap <= 0:
        return {"requested": 0, "saved": 0, "blocked": 0}
    out.parent.mkdir(parents=True, exist_ok=True)
    done = existing_keys(out)
    saved = blocked = 0
    # 阶段一：PMC OA 全文
    for row in (rows if use_pmc else []):
        if saved >= cap:
            break
        m = re.search(r"PMC(\d+)", row.get("url") or "")
        if not m:
            continue
        pmcid = "PMC" + m.group(1)
        if pmcid in done:
            continue
        try:
            art = pmc_fulltext(pmcid)
        except Exception as e:  # 单篇失败不影响整批
            print(f"[lit] 全文 {pmcid} 失败：{type(e).__name__}: {str(e)[:70]}", flush=True)
            time.sleep(sleep_s)
            continue
        if not art.get("text"):
            blocked += 1
            done.add(pmcid)
            time.sleep(sleep_s)
            continue
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "key": pmcid,
                "text": art["title"] + "。" + art["text"],
                "title": art["title"],
                "db": "PMC",
                "source": "pmc_oa",
                "url": art["url"],
                "date": row.get("date") or "",
                "query": row.get("query") or "",
                "license": art["license"],
                "open_access": True,
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }, ensure_ascii=False) + "\n")
        done.add(pmcid)
        saved += 1
        print(f"[lit] 全文 {pmcid} {art['chars']} 字符", flush=True)
        time.sleep(sleep_s)
    # 阶段二：有 DOI 但不在 PMC 的，问 Unpaywall 要合法 OA 位置
    for row in (rows if use_unpaywall else []):
        if saved >= cap:
            break
        doi = (row.get("doi") or "").strip()
        if not doi or doi.lower() in done:
            continue
        try:
            oa = unpaywall_oa(doi)
        except Exception as e:
            print(f"[lit] Unpaywall {doi} 失败：{type(e).__name__}: {str(e)[:60]}", flush=True)
            time.sleep(sleep_s)
            continue
        if not oa.get("is_oa") or not oa.get("best_url"):
            blocked += 1
            done.add(doi.lower())
            time.sleep(sleep_s)
            continue
        try:
            art = oa_html_text(oa["best_url"])
        except Exception as e:
            print(f"[lit] OA 页 {doi} 抓取失败：{type(e).__name__}: {str(e)[:60]}", flush=True)
            done.add(doi.lower())
            time.sleep(sleep_s)
            continue
        if not art.get("text") or art["chars"] < 800:
            blocked += 1
            done.add(doi.lower())
            time.sleep(sleep_s)
            continue
        with out.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps({
                "key": doi.lower(),
                "text": (oa.get("title") or row.get("title") or "") + "。" + art["text"],
                "title": oa.get("title") or row.get("title") or "",
                "db": "Unpaywall",
                "source": "unpaywall",
                "url": art["url"],
                "date": row.get("date") or "",
                "query": row.get("query") or "",
                "license": oa.get("license") or "",
                "open_access": True,
                "host": oa.get("host") or "",
                "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }, ensure_ascii=False) + "\n")
        done.add(doi.lower())
        saved += 1
        print(f"[lit] OA 全文 {doi} {art['chars']} 字符（{oa.get('host') or '?'}）", flush=True)
        time.sleep(sleep_s)
    return {"requested": cap, "saved": saved, "blocked": blocked, "out": str(out)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--topics", default="", help="逗号分隔的主题；留空用 --topics-file 或内置默认")
    ap.add_argument("--topics-file", default="")
    ap.add_argument("--per-topic", type=int, default=25)
    ap.add_argument("--out", default="data/corpus_lit/abstracts.jsonl")
    ap.add_argument("--report", default="eval/reports/literature_harvest.json")
    ap.add_argument("--fulltext", type=int, default=0,
                    help="再补多少篇 PMC 开放获取全文（只收 CC 许可，0 表示不取）")
    ap.add_argument("--fulltext-out", default="data/corpus_lit/fulltext.jsonl")
    ap.add_argument("--no-pmc", action="store_true", help="只走 Unpaywall，不补 PMC 全文")
    ap.add_argument("--no-unpaywall", action="store_true", help="只补 PMC 全文，不问 Unpaywall")
    ap.add_argument("--fulltext-from", default="",
                    help="从既有 abstracts.jsonl 补全文（不回源检索），DOI 取记录 doi 或 doi.org 链接")
    a = ap.parse_args()

    if a.topics:
        topics = [t.strip() for t in a.topics.split(",") if t.strip()]
    elif a.topics_file:
        topics = [l.strip() for l in Path(a.topics_file).read_text(encoding="utf-8").splitlines()
                  if l.strip() and not l.startswith("#")]
    else:
        topics = DEFAULT_TOPICS

    out = Path(a.out) if Path(a.out).is_absolute() else ROOT / a.out
    if a.fulltext_from and a.fulltext > 0:
        src = Path(a.fulltext_from) if Path(a.fulltext_from).is_absolute() else ROOT / a.fulltext_from
        rows = []
        for line in src.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not rec.get("doi") and "doi.org/" in (rec.get("url") or ""):
                rec["doi"] = (rec["url"].split("doi.org/", 1)[1]).strip()
            rows.append(rec)
        ft_out = Path(a.fulltext_out) if Path(a.fulltext_out).is_absolute() else ROOT / a.fulltext_out
        stats = {"backfill_from": str(src), "records_scanned": len(rows)}
        stats["fulltext"] = harvest_fulltext(rows, ft_out, a.fulltext,
                                                   use_pmc=not a.no_pmc, use_unpaywall=not a.no_unpaywall)
        rep = Path(a.report) if Path(a.report).is_absolute() else ROOT / a.report
        rep.parent.mkdir(parents=True, exist_ok=True)
        rep.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[lit] 从 {src.name} 补全文：{stats['fulltext']}")
        return 0
    t0 = time.time()
    stats = harvest(topics, a.per_topic, out)
    stats["sec"] = round(time.time() - t0, 1)
    if a.fulltext > 0:
        ft_out = Path(a.fulltext_out) if Path(a.fulltext_out).is_absolute() else ROOT / a.fulltext_out
        stats["fulltext"] = harvest_fulltext(stats.pop("records", []), ft_out, a.fulltext)
    else:
        stats.pop("records", None)
    rep = Path(a.report) if Path(a.report).is_absolute() else ROOT / a.report
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[lit] 合计新增 {stats['added']} 条（跳过过短 {stats['skipped_short']}），"
          f"分源 {stats['per_source']}，用时 {stats['sec']}s → {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


