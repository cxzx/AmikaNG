"""把"能检索"变成"进训练"：按主题抓题录+摘要，落成可被训练直接吃的语料。

为什么单独一个脚本：
- `academic_portal` 只负责"检索"，`literature_auth` 只负责"按账号取数"，两者都不落地；
  训练只认 `{"text": ...}` 的 JSONL。中间这一段原来缺着，等于"能查不能用"。
- 每条都带来源与许可：`source`（哪个库）、`url`（原文/DOI/PMC 链接）、`query`（检索词）、
  `fetched_at`（时间）、`license`（PMC OA 才标 CC/开放获取，其余标 metadata-only）。
- 只存**标题 + 摘要**，不存全文、不存 PDF；同一篇按 DOI/PMID/标题指纹去重，跨主题只留一条。

用法（默认最近 2 天 = 昨天+今天，并导出训练问答）：
    python scripts/harvest_literature.py --recent-days 2 --export-qa
    python scripts/harvest_literature.py --recent-days 0 --topics-file data/lit_topics.txt --per-topic 40 --out data/corpus_lit/abstracts.jsonl
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from amika_ng.academic_portal import (arxiv_search, crossref_search,  # noqa: E402
                                      default_qa_out, europepmc_search, oa_html_text, openalex_search,
                                      pmc_fulltext, portal_to_qa, pubmed_search, unpaywall_oa)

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


def date_window(days: int = 2, today: date | None = None) -> tuple[str, str]:
    """返回最近 N 天日期窗口（默认 2 天 = 昨天 + 今天），ISO 格式。"""
    end = today or date.today()
    start = end - timedelta(days=max(1, int(days)) - 1)
    return start.isoformat(), end.isoformat()


def parse_day(value: str) -> date | None:
    """只解析完整年月日；只有年份/空值返回 None（不冒充最近论文）。"""
    m = re.match(r"^\s*(\d{4})[-/](\d{1,2})[-/](\d{1,2})", str(value or ""))
    if not m:
        return None
    try:
        return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def in_window(value: str, d1: date, d2: date) -> bool:
    d = parse_day(value)
    return bool(d and d1 <= d <= d2)


def _call_source(fn, topic: str, size: int, date_from: str, date_to: str):
    """统一调用各文献接口；旧接口/测试桩不接受日期参数时自动退回 size-only。"""
    try:
        return fn(topic, size=size, date_from=date_from, date_to=date_to, sort_by="date")
    except TypeError:
        try:
            return fn(topic, size=size, date_from=date_from, date_to=date_to)
        except TypeError:
            return fn(topic, size=size)


# 主题闸：每组至少命中一个词才算相关，避免 Crossref/Europe PMC 把
# "large language model agent" 的匹配拉到牙科或外语教学论文上。
RELEVANCE_GATES: list[tuple[tuple[str, ...], tuple[tuple[str, ...], ...]]] = [
    (("agent", "agentic"), (("agent", "agentic", "multi-agent", "tool use", "tool-using"),
                             ("llm", "language model", "large language model", "foundation model"))),
    (("memory",), (("long-term memory", "long-term memories", "long term memory", "episodic memory",
                    "semantic memory", "memory retrieval", "memory bank", "memory module",
                    "memory-augmented", "memory management"),
                   ("llm", "language model", "agent", "transformer", "neural", "deep learning",
                    "machine learning", "computational"))),
    (("continual", "lifelong"), (("continual learning", "continual pretraining", "catastrophic forgetting",
                                   "lifelong learning", "incremental learning", "zero-forgetting",
                                   "anti-forgetting", "continual"),)),
    (("compress", "quantiz", "distill", "prun"), (("model compression", "llm compression", "quantization",
                                                     "quantized", "distillation", "pruning", "low-bit",
                                                     "double-quantization", "kv compression",
                                                     "knowledge distillation"),
                                                    ("language model", "llm", "transformer",
                                                     "mixture-of-experts", "moe", "gguf"))),
    (("multimodal",), (("multimodal", "multi-modal", "vision-language", "vision language"),)),
    (("emotion", "empath", "affective"), (("emotion recognition", "affective computing", "empathetic",
                                           "emotional support", "emotion-aware", "emotion aware"),
                                          ("chatbot", "dialogue", "conversational", "counseling", "speech",
                                           "facial", "llm", "language model", "agent"))),
    (("curriculum",), (("curriculum learning", "curriculum", "training curriculum"),)),
    (("reinforcement",), (("reinforcement learning", "rlhf", "ppo", "dpo", "preference optimization"),)),
]


def _norm_blob(row: dict) -> str:
    blob = ((row.get("title") or "") + " " + (row.get("abstract") or "")).lower()
    return blob.replace("llms", "large language model").replace("llm", "large language model")


def _topic_tokens(topic: str) -> list[str]:
    stop = {"the", "and", "for", "with", "from", "into", "using", "based", "large", "model"}
    toks = [t for t in re.findall(r"[a-z0-9]+", (topic or "").lower()) if len(t) >= 3 and t not in stop]
    return toks


def _hit(blob: str, term: str) -> bool:
    """英文词项按词边界匹配，避免 pain 命中 ai、affects 命中 affect。"""
    term = (term or "").lower().strip()
    if not term:
        return False
    if re.fullmatch(r"[a-z0-9][a-z0-9\- ]*", term):
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", blob))
    return term in blob


def relevance_score(topic: str, row: dict) -> float:
    """返回 0 表示不相关；>0 越大越相关（主题闸 + 词面覆盖）。"""
    blob = _norm_blob(row)
    low = (topic or "").lower()
    for triggers, groups in RELEVANCE_GATES:
        if any(t in low for t in triggers):
            if not all(any(_hit(blob, k) for k in grp) for grp in groups):
                return 0.0
            toks = _topic_tokens(topic)
            cov = sum(1 for t in toks if _hit(blob, t)) / max(1, len(toks))
            return 1.0 + cov
    toks = _topic_tokens(topic)
    if not toks:
        return 1.0 if blob.strip() else 0.0
    hit = sum(1 for t in toks if _hit(blob, t))
    cov = hit / len(toks)
    return cov if hit >= max(1, int(len(toks) * 0.6 + 0.999)) and cov >= 0.6 else 0.0


def _record(row: dict, name: str, topic: str, key: str) -> dict:
    return {
        "key": key,
        "text": as_text(row),
        "title": row.get("title") or "",
        "authors": [str(a) for a in (row.get("authors") or []) if str(a).strip()],
        "venue": row.get("source") or row.get("venue") or "",
        "abstract": (row.get("abstract") or "").strip(),
        "db": row.get("db") or name,
        "source": name,
        "url": row.get("link") or row.get("url") or "",
        "link": row.get("link") or row.get("url") or "",
        "date": row.get("date") or "",
        "query": topic,
        "doi": (row.get("doi") or "").strip(),
        "license": ("open-access" if (row.get("open_access") or row.get("is_oa")) else "metadata-only"),
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def harvest(topics: list[str], per_topic: int, out: Path, *, sleep_s: float = CALL_GAP,
            recent_days: int | None = None, today: date | None = None) -> dict:
    """采集题录+摘要。

    recent_days=None：沿用旧行为（逐主题、逐源顺序抓取直到填满）；
    recent_days=N：只用最近 N 天窗口（默认 2=昨天+今天），所有源都查，按日期倒序合并去重。
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    seen = existing_keys(out)
    added = skipped = 0
    per_source: dict[str, int] = {}
    written: list[dict] = []
    window = None
    if recent_days:
        d1s, d2s = date_window(int(recent_days), today=today)
        d1, d2 = date.fromisoformat(d1s), date.fromisoformat(d2s)
        window = (d1s, d2s)
    else:
        d1s = d2s = ""
    with out.open("a", encoding="utf-8") as fh:
        for topic in topics:
            got = 0
            if recent_days:
                # 最新模式：所有接口都问一遍，先收齐窗口内候选，再按日期倒序取前 per_topic
                candidates: list[tuple[dict, str]] = []
                for name, fn in SOURCES:
                    try:
                        res = _call_source(fn, topic, min(50, max(25, per_topic)), d1s, d2s)
                    except Exception as e:  # 单个源限流/网络抖动：换下一个源，不编数据
                        print(f"[lit] {name} 失败：{type(e).__name__}: {str(e)[:90]}", flush=True)
                        time.sleep(sleep_s)
                        continue
                    for row in res.get("results") or []:
                        if not in_window(row.get("date") or "", d1, d2):
                            continue
                        if relevance_score(topic, row) <= 0:
                            skipped += 1
                            continue
                        candidates.append((row, name))
                    time.sleep(sleep_s)
                candidates.sort(key=lambda x: (str(x[0].get("date") or ""), relevance_score(topic, x[0])),
                                reverse=True)
                for row, name in candidates:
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
                    rec = _record(row, name, topic, key)
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written.append(rec)
                    added += 1
                    got += 1
                    per_source[name] = per_source.get(name, 0) + 1
                fh.flush()
                print(f"[lit] 「{topic}」最近 {recent_days} 天新增 {got} 条", flush=True)
                continue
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
                    rec = _record(row, name, topic, key)
                    fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
                    written.append(rec)
                    added += 1
                    got += 1
                    per_source[name] = per_source.get(name, 0) + 1
                fh.flush()
                time.sleep(sleep_s)
            print(f"[lit] 「{topic}」新增 {got} 条", flush=True)
    out_stats = {"topics": len(topics), "added": added, "skipped_short": skipped,
                 "per_source": per_source, "out": str(out), "total_lines": len(seen),
                 "records": written}
    if window:
        out_stats["window"] = list(window)
    return out_stats


def export_training_pairs(rows: list[dict], out_path: Path) -> dict:
    """把文献摘要记录转成自研模型训练问答 JSONL（含摘要内容，不只题录）。"""
    qa = portal_to_qa(rows)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    seen: set[tuple[str, str]] = set()
    n = 0
    with out_path.open("w", encoding="utf-8", newline="\n") as fh:
        for item in qa:
            key = (str(item.get("user") or ""), str(item.get("assistant") or ""))
            if not key[0] or not key[1] or key in seen:
                continue
            seen.add(key)
            fh.write(json.dumps(item, ensure_ascii=False) + "\n")
            n += 1
    return {"pairs": n, "out": str(out_path), "records": len(rows)}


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
    ap.add_argument("--recent-days", type=int, default=2,
                    help="只收最近 N 天（默认 2=昨天+今天；0 表示沿用旧的全日期抓取）")
    ap.add_argument("--export-qa", action="store_true",
                    help="把本次摘要导出成自研模型训练问答（默认写入 supermodel/paper_corpus/paper_pairs.jsonl）")
    ap.add_argument("--qa-out", default="", help="训练问答输出路径；留空用默认自研模型 store")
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
    stats = harvest(topics, a.per_topic, out, recent_days=(a.recent_days if a.recent_days > 0 else None))
    stats["sec"] = round(time.time() - t0, 1)
    if a.fulltext > 0:
        ft_out = Path(a.fulltext_out) if Path(a.fulltext_out).is_absolute() else ROOT / a.fulltext_out
        stats["fulltext"] = harvest_fulltext(stats.pop("records", []), ft_out, a.fulltext)
    else:
        stats.pop("records", None)
    if a.export_qa:
        qa_out = Path(a.qa_out) if a.qa_out else default_qa_out()
        rows = []
        for line in out.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or not rec.get("title"):
                continue
            if a.recent_days > 0:
                d1s, d2s = date_window(a.recent_days)
                if not in_window(rec.get("date") or "", date.fromisoformat(d1s), date.fromisoformat(d2s)):
                    continue
            rows.append(rec)
        stats["qa_export"] = export_training_pairs(rows, qa_out)
    rep = Path(a.report) if Path(a.report).is_absolute() else ROOT / a.report
    rep.parent.mkdir(parents=True, exist_ok=True)
    rep.write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[lit] 合计新增 {stats['added']} 条（跳过过短 {stats['skipped_short']}），"
          f"分源 {stats['per_source']}，用时 {stats['sec']}s → {out}")
    if stats.get("qa_export"):
        qe = stats["qa_export"]
        print(f"[lit] 训练问答 {qe['pairs']} 对（{qe['records']} 条摘要）→ {qe['out']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


