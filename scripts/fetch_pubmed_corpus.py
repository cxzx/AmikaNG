"""PubMed 英文医学语料抓取（AmikaNG 自研语料管线，公共 API，不用卡密）。

用法：
    python scripts/fetch_pubmed_corpus.py --per-topic 150
    python scripts/fetch_pubmed_corpus.py --per-topic 50 --out data/medical/en

设计要点（都是踩过坑换来的）：
1. 源是 NCBI E-utilities 公共接口，不依赖任何第三方卡密门户，商家跑路也不影响；
2. 只取元数据 + 摘要，不碰正文；license 字段写死为 NCBI-public-abstract，正文另议；
3. 本机 Clash 做 MITM（自签证书），https 直连会 CERTIFICATE_VERIFY_FAILED，故显式传 SSL 上下文；
4. 链路会偶发 UNEXPECTED_EOF，必须带重试与退避，按 10 条一批请求；
5. 断点续跑：按 pmid 去重，已存在的记录不重复抓。
"""
from __future__ import annotations

import argparse
import json
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
UA = {"User-Agent": "AmikaNG-medical-corpus/0.2 (academic use; contact: project maintainer)"}
CTX = ssl._create_unverified_context()

TOPICS = {
    "internal_medicine": "internal medicine[MeSH] AND hasabstract[text] AND english[lang]",
    "pharmacology": "pharmacology[MeSH] AND hasabstract[text] AND english[lang]",
    "clinical_guideline": "practice guideline[pt] AND hasabstract[text] AND english[lang]",
    "nursing_care": "nursing care[MeSH] AND hasabstract[text] AND english[lang]",
    "surgery": "surgical procedures, operative[MeSH] AND hasabstract[text] AND english[lang]",
    "radiology": "radiology[MeSH] AND hasabstract[text] AND english[lang]",
    "emergency_medicine": "emergency medicine[MeSH] AND hasabstract[text] AND english[lang]",
    "oncology": "medical oncology[MeSH] AND hasabstract[text] AND english[lang]",
    # 中医药：PubMed 有独立 MeSH 标引，是英文侧最可靠的抓取入口
    "tcm_general": "medicine, chinese traditional[MeSH] AND hasabstract[text] AND english[lang]",
    "acupuncture": "acupuncture therapy[MeSH] AND hasabstract[text] AND english[lang]",
    "chinese_herbal": "drugs, chinese herbal[MeSH] AND hasabstract[text] AND english[lang]",
}


def _get(path: str, params: dict, retries: int = 4) -> str:
    url = f"{EUTILS}/{path}?{urllib.parse.urlencode(params)}"
    last = ""
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45, context=CTX) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # 断连 / 证书 / 限流 都退避重试
            last = f"{type(e).__name__}: {e}"
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"请求失败 {path}: {last}")


def esearch(term: str, retmax: int, mindate: str = "", maxdate: str = "") -> list[str]:
    params = {"db": "pubmed", "term": term, "retmax": retmax, "retmode": "xml"}
    if mindate and maxdate:
        # 实测：不带日期窗口时 ESearch 返回的全是最新一年（全部 2026），
        # 语料会退化成"只有当年文献"，训练分布严重偏斜。必须显式给窗口。
        params.update({"datetype": "pdat", "mindate": mindate, "maxdate": maxdate, "sort": "relevance"})
    xml = _get("esearch.fcgi", params)
    return re.findall(r"<Id>(\d+)</Id>", xml)


def _clean(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()


def efetch(ids: list[str]) -> list[dict]:
    xml = _get("efetch.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
    out = []
    for art in re.findall(r"<PubmedArticle>.*?</PubmedArticle>", xml, re.S):
        def one(tag: str) -> str:
            m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", art, re.S)
            return _clean(m.group(1)) if m else ""

        abstract = _clean(" ".join(re.findall(r"<AbstractText[^>]*>(.*?)</AbstractText>", art, re.S)))
        mesh = [_clean(m) for m in re.findall(r"<DescriptorName[^>]*>(.*?)</DescriptorName>", art, re.S)]
        rec = {
            "pmid": one("PMID"),
            "title": one("ArticleTitle"),
            "abstract": abstract,
            "journal": one("Title"),
            "year": one("Year"),
            "mesh": mesh,
            "lang": "en",
        }
        if rec["pmid"] and rec["title"]:
            out.append(rec)
    return out


def existing_pmids(path: Path) -> set[str]:
    if not path.exists():
        return set()
    seen = set()
    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                seen.add(json.loads(line)["pmid"])
            except Exception:
                continue
    return seen


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-topic", type=int, default=150)
    ap.add_argument("--out", default="data/medical/en")
    ap.add_argument("--topics", default="")
    ap.add_argument("--mindate", default="", help="起始年（pdat 窗口），用于补历史年份，避免只抓到当年")
    ap.add_argument("--maxdate", default="", help="结束年（pdat 窗口）")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    topics = {k: v for k, v in TOPICS.items() if not args.topics or k in args.topics.split(",")}

    grand = 0
    for tag, term in topics.items():
        dst = out_dir / f"pubmed_{tag}.jsonl"
        seen = existing_pmids(dst)
        try:
            ids = [i for i in esearch(term, args.per_topic, args.mindate, args.maxdate) if i not in seen]
        except Exception as e:
            print(f"[{tag}] 检索失败：{e}", flush=True)
            continue
        got = 0
        with dst.open("a", encoding="utf-8") as f:
            for i in range(0, len(ids), 10):
                try:
                    recs = efetch(ids[i:i + 10])
                except Exception as e:
                    print(f"[{tag}] 批次失败 {i}：{e}", flush=True)
                    continue
                for r in recs:
                    if r["pmid"] in seen:
                        continue
                    seen.add(r["pmid"])
                    r.update({"source": "PubMed", "license": "NCBI-public-abstract",
                              "ai_generated": False, "topic": tag, "lang": "en"})
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    got += 1
                time.sleep(0.4)
        grand += got
        print(f"[{tag}] +{got} 条，累计 {len(seen)} 条 -> {dst.name}", flush=True)
    print(f"TOTAL +{grand}", flush=True)


if __name__ == "__main__":
    main()