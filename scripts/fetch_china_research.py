"""中国研究语料抓取：PubMed 里"中国机构产出 + 中文期刊"的医学文献（公共 API，不用卡密）。

用法：
    python scripts/fetch_china_research.py --per-topic 120 --mindate 2013 --maxdate 2026
    python scripts/fetch_china_research.py --per-topic 40 --topics china_tcm
    python scripts/fetch_china_research.py --build      # 只做去重与统计，不抓取

与英文通用线的差别（都是实测出来的）：
1. 双轴取样：`china[ad]`（中国机构发表，多为英文）+ `chinese[la]`（中文期刊）。
   只按语种取会漏掉中国学者发在英文刊上的主流成果；只按机构取会漏掉纯中文文献。
2. 中文期刊在 PubMed 常只有英文摘要，但会带 <VernacularTitle>（中文原题），
   所以额外的 `vernacular_title` 字段必须留，靠它才能做中英对照与检索。
3. `lang` 按 <Language> 判，chi → zh，其余 en；下游中英评测要分开记分，不能混。
4. `affiliation` 保留第一作者机构，用于"中国研究"归属核验，可追溯。
5. 只存元数据 + 摘要，正文不碰；license 记 NCBI-public-abstract。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import ssl
import time
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
UA = {"User-Agent": "AmikaNG-medical-corpus/0.3 (academic use; contact: project maintainer)"}
# 本机 Clash 做 MITM（自签证书），不显式关校验会 CERTIFICATE_VERIFY_FAILED
CTX = ssl._create_unverified_context()

# 主题只写 MeSH 轴，China 双轴条件在 main 里统一拼接，避免每个主题重复写错
CHINA_TOPICS = {
    "china_tcm": "(medicine, chinese traditional[MeSH] OR acupuncture therapy[MeSH] OR drugs, chinese herbal[MeSH])",
    "china_oncology": "neoplasms[MeSH]",
    "china_cardiology": "cardiovascular diseases[MeSH]",
    "china_infectious": "(communicable diseases[MeSH] OR covid-19[MeSH])",
    "china_respiratory": "respiratory tract diseases[MeSH]",
    "china_public_health": "public health[MeSH]",
    "china_endocrine": "(diabetes mellitus[MeSH] OR endocrine system diseases[MeSH])",
    "china_neurology": "nervous system diseases[MeSH]",
    "china_psychiatry": "mental disorders[MeSH]",
    "china_pharmacy": "pharmacology[MeSH]",
    "china_nursing": "nursing[MeSH]",
    "china_surgery": "surgical procedures, operative[MeSH]",
    "china_imaging": "diagnostic imaging[MeSH]",
    "china_pediatrics": "pediatrics[MeSH]",
}

CHINA_AXIS = "(china[ad] OR chinese[la])"


def _get(path: str, params: dict, retries: int = 4) -> str:
    url = f"{EUTILS}/{path}?{urllib.parse.urlencode(params)}"
    last = ""
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=45, context=CTX) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # 断连 / 证书 / 限流 一律退避重试
            last = f"{type(e).__name__}: {e}"
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"请求失败 {path}: {last}")


def esearch(term: str, retmax: int, mindate: str = "", maxdate: str = "") -> list[str]:
    params = {"db": "pubmed", "term": term, "retmax": retmax, "retmode": "xml"}
    if mindate and maxdate:
        # 不带窗口时 ESearch 只给最新一年，语料会退化成"全是当年"，必须显式给 pdat
        params.update({"datetype": "pdat", "mindate": mindate, "maxdate": maxdate, "sort": "relevance"})
    return re.findall(r"<Id>(\d+)</Id>", _get("esearch.fcgi", params))


def _clean(s: str) -> str:
    # 中文期刊摘要里全是 &#x4fde; / &amp; / &#xa0; 这类实体，不解码会把汉字写成乱码进语料
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(s or ""))).strip()


def efetch(ids: list[str], topic: str) -> list[dict]:
    xml = _get("efetch.fcgi", {"db": "pubmed", "id": ",".join(ids), "retmode": "xml"})
    out = []
    for art in re.findall(r"<PubmedArticle>.*?</PubmedArticle>", xml, re.S):
        def one(tag: str) -> str:
            m = re.search(rf"<{tag}[^>]*>(.*?)</{tag}>", art, re.S)
            return _clean(m.group(1)) if m else ""

        abstract = _clean(" ".join(re.findall(r"<AbstractText[^>]*>(.*?)</AbstractText>", art, re.S)))
        if not abstract:
            continue  # 没摘要的文献对训练没用，直接丢
        lang_raw = one("Language").lower()
        rec = {
            "pmid": one("PMID"),
            "title": one("ArticleTitle"),
            "vernacular_title": one("VernacularTitle"),
            "abstract": abstract,
            "journal": one("Title"),
            "year": one("Year"),
            "mesh": [_clean(m) for m in re.findall(r"<DescriptorName[^>]*>(.*?)</DescriptorName>", art, re.S)],
            "lang": "zh" if lang_raw in ("chi", "zho") else "en",
            "affiliation": one("Affiliation"),
            "topic": topic,
            "country_axis": "china",
            "source": "pubmed",
            "license": "NCBI-public-abstract",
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


def fetch(per_topic: int, out: Path, topics: list[str], mindate: str, maxdate: str) -> Counter:
    stat: Counter = Counter()
    for name in topics:
        term = f"{CHINA_TOPICS[name]} AND hasabstract[text] AND {CHINA_AXIS}"
        path = out / f"{name}.jsonl"
        seen = existing_pmids(path)
        ids = [i for i in esearch(term, per_topic, mindate, maxdate) if i not in seen]
        got = 0
        with path.open("a", encoding="utf-8") as f:
            for i in range(0, len(ids), 10):
                batch = ids[i:i + 10]
                try:
                    recs = efetch(batch, name)
                except Exception as e:
                    print(f"  ! {name} 批次失败 {e}")
                    continue
                for r in recs:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
                    got += 1
                f.flush()
                time.sleep(0.5)  # NCBI 无 key 限 3 次/秒，留余量
        stat[name] = got
        print(f"√ {name}: +{got}")
        time.sleep(0.5)
    return stat


def build(out: Path) -> dict:
    """按 pmid 跨文件去重 + 统计。去重是必须的：同一篇论文会同时命中多个科室主题。"""
    seen: set[str] = set()
    dup = 0
    recs: list[dict] = []
    for p in sorted(out.glob("*.jsonl")):
        kept: list[str] = []
        for line in p.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                r = json.loads(line)
            except Exception:
                continue
            pmid = r.get("pmid")
            if not pmid:
                continue
            if pmid in seen:  # 同一篇论文会同时命中多个科室主题
                dup += 1
                continue
            seen.add(pmid)
            recs.append(r)
            kept.append(json.dumps(r, ensure_ascii=False))
        p.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
    years = sorted(int(r["year"]) for r in recs if str(r.get("year", "")).isdigit())
    langs = Counter(r.get("lang") for r in recs)
    tops = Counter(r.get("topic") for r in recs)
    stat = {
        "records_unique": len(recs),
        "duplicates_removed": dup,
        "topics": len(tops),
        "topic_counts": dict(sorted(tops.items())),
        "journals": len({r.get("journal") for r in recs if r.get("journal")}),
        "lang_counts": dict(langs),
        "with_vernacular_title": sum(1 for r in recs if r.get("vernacular_title")),
        "with_mesh": sum(1 for r in recs if r.get("mesh")),
        "with_affiliation": sum(1 for r in recs if r.get("affiliation")),
        "year_min": years[0] if years else 0,
        "year_max": years[-1] if years else 0,
        "abstract_char_median": sorted(len(r["abstract"]) for r in recs)[len(recs) // 2] if recs else 0,
    }
    (out / "_stats.json").write_text(json.dumps(stat, ensure_ascii=False, indent=2), encoding="utf-8")
    return stat


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-topic", type=int, default=120)
    ap.add_argument("--out", default="data/medical/cn")
    ap.add_argument("--topics", default="")
    ap.add_argument("--mindate", default="2013")
    ap.add_argument("--maxdate", default="2026")
    ap.add_argument("--build", action="store_true", help="只去重统计，不抓取")
    a = ap.parse_args()

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    topics = [t.strip() for t in a.topics.split(",") if t.strip()] or list(CHINA_TOPICS)
    unknown = [t for t in topics if t not in CHINA_TOPICS]
    if unknown:
        raise SystemExit(f"未知主题: {unknown}")

    if not a.build:
        fetch(a.per_topic, out, topics, a.mindate, a.maxdate)
    stat = build(out)
    print(json.dumps(stat, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()