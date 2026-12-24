"""把中国研究语料（PubMed 侧）打包成可发布形态：数据卡 + 统计清单 + Kaggle 目录。

用法：
    python scripts/build_china_dataset.py --src data/medical/cn --stage build/kaggle/medical-china-cn

与英文通用线的差别：
    - 这里同时含 zh（中文期刊）与 en（中国机构发在英文刊）两类，统计必须分开给，
      因为中英文评测要分开记分，混在一起看会误判"中文能力已覆盖"；
    - 额外统计 vernacular_title（中文原题）覆盖率——这是做中英对照的唯一抓手。
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

REQUIRED = ("pmid", "title", "abstract", "source", "license")


def load(paths: list[Path]) -> tuple[list[dict], int]:
    recs, bad = [], 0
    seen: set[str] = set()
    for p in paths:
        with p.open(encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    bad += 1
                    continue
                if any(k not in r for k in REQUIRED):
                    bad += 1
                    continue
                pid = str(r.get("pmid") or "")
                if pid and pid in seen:  # 跨主题重复（同一篇同时命中多个科室）
                    continue
                seen.add(pid)
                recs.append(r)
    return recs, bad


def stats(recs: list[dict]) -> dict:
    lens = sorted(len(r.get("abstract") or "") for r in recs)
    years = sorted(int(r["year"]) for r in recs if str(r.get("year", "")).isdigit())
    lang = Counter(r.get("lang") for r in recs)

    def pct(rank: float) -> int:
        if not lens:
            return 0
        return lens[min(len(lens) - 1, int(rank * (len(lens) - 1)))]

    return {
        "records": len(recs),
        "unique_pmids": len({r["pmid"] for r in recs}),
        "lang_counts": dict(lang),
        "lang_share_pct": {k: round(100 * v / len(recs), 1) for k, v in lang.items()} if recs else {},
        "topic_counts": dict(sorted(Counter(r.get("topic") for r in recs).items())),
        "journals": len({r.get("journal") for r in recs if r.get("journal")}),
        "mesh_coverage_pct": round(100 * sum(1 for r in recs if r.get("mesh")) / len(recs), 1) if recs else 0,
        "vernacular_title_pct": round(100 * sum(1 for r in recs if r.get("vernacular_title")) / len(recs), 1) if recs else 0,
        "affiliation_pct": round(100 * sum(1 for r in recs if r.get("affiliation")) / len(recs), 1) if recs else 0,
        "abstract_char_p50": pct(0.50),
        "abstract_char_p90": pct(0.90),
        "year_min": years[0] if years else "",
        "year_max": years[-1] if years else "",
        "total_abstract_chars": sum(lens),
        "licenses": dict(Counter(r.get("license") for r in recs)),
    }


README_TMPL = """# 中国医学研究文摘语料（AmikaNG）

面向"中国研究"能力的**开放元数据 + 摘要**集合，取自 NCBI PubMed 公共接口。

## 采样方式（双轴，缺一不可）

- `china[ad]`：中国机构发表——覆盖中国学者发在国际英文刊上的主流成果；
- `chinese[la]`：中文期刊——覆盖只在中文刊发表的文献。

只按语种取会漏掉中国学者的英文论文；只按机构取会漏掉纯中文文献。两条轴都要。

## 内容

- 记录数：**{records}**
- 语言分布：{lang_line}（中文期刊多只有英文摘要，但带中文原题 `vernacular_title`）
- 主题分档：{topic_line}
- 期刊数：{journals}
- 时间跨度：{year_min} – {year_max}
- MeSH 覆盖率：**{mesh_coverage_pct}%**
- 中文原题覆盖率：{vernacular_title_pct}%
- 机构字段覆盖：{affiliation_pct}%
- 摘要字符数：p50 = {abstract_char_p50}，p90 = {abstract_char_p90}

## 字段

| 字段 | 说明 |
|---|---|
| `pmid` | PubMed 唯一编号 |
| `title` | 标题（中文期刊此处多为英文译题） |
| `vernacular_title` | 原文标题，中文期刊为中文原题，空缺表示源数据没有 |
| `abstract` | 摘要纯文本 |
| `journal` | 期刊名 |
| `year` | 发表年份 |
| `mesh` | MeSH 主题词数组 |
| `lang` | `zh` / `en`，按 PubMed Language 字段判定 |
| `affiliation` | 第一作者机构，用于中国研究归属核验 |
| `topic` | 抓取主题分档 |
| `source` / `license` | `pubmed` / `NCBI-public-abstract` |

## 来源与许可

经 NCBI E-utilities 公开接口获取，**只含元数据与摘要**，不含正文、图表、补充材料。
摘要版权归原作者与出版方，按学术研究用途合理引用发布；需正文请回出版方获取授权。

## 不能用来做什么

- 不能作为临床诊断或用药依据；模型输出必须带“非医学建议”声明；
- 不含患者个体数据，也不得把外部病历混入；
- 不能当作疗效定论：摘要只是作者观点；
- 中文部分不能因为存在就当“中文医学能力已到位”——中文刊摘要多为英文，中文正文覆盖另有专门管线。

## 复现

```bash
python scripts/fetch_china_research.py --per-topic 120 --mindate 2013 --maxdate 2026
python scripts/build_china_dataset.py --src data/medical/cn --stage build/kaggle/medical-china-cn
```

生成时间：{generated}
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="data/medical/cn")
    ap.add_argument("--stage", default="build/kaggle/medical-china-cn")
    ap.add_argument("--manifest", default="docs/datasets/medical_china.manifest.json")
    ap.add_argument("--slug", default="amika-ng-china-medical-research-abstracts")
    args = ap.parse_args()

    src = Path(args.src)
    paths = [p for p in sorted(src.glob("*.jsonl"))]
    if not paths:
        raise SystemExit(f"没有找到语料文件：{src}")
    recs, bad = load(paths)
    st = stats(recs)
    now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %z")

    stage = Path(args.stage)
    stage.mkdir(parents=True, exist_ok=True)
    for p in paths:
        (stage / p.name).write_bytes(p.read_bytes())

    lang_line = "、".join(f"{k} {v} 条" for k, v in sorted(st["lang_counts"].items()))
    topic_line = "、".join(f"{k} {v}" for k, v in st["topic_counts"].items())
    (stage / "README.md").write_text(
        README_TMPL.format(lang_line=lang_line, topic_line=topic_line, generated=now, **st),
        encoding="utf-8")

    meta = {
        "title": "China Medical Research Abstracts (ZH/EN) — AmikaNG corpus",
        "id": f"terryzhangku/{args.slug}",
        "licenses": [{"name": "other"}],
        "subtitle": f"{st['records']} China-affiliated & Chinese-language medical abstracts with MeSH",
        "description": (
            f"中国医学研究文摘语料，共 {st['records']} 条，双轴采样（中国机构 + 中文期刊），"
            f"语言分布 {lang_line}，覆盖 {len(st['topic_counts'])} 个主题。"
            "字段：pmid/title/vernacular_title/abstract/journal/year/mesh/lang/affiliation/topic/source/license。"
            "仅含元数据与摘要，不含正文。摘自 NCBI E-utilities 公共接口。不得用于临床诊断或用药决策。"
        ),
        "resources": [],
    }
    (stage / "dataset-metadata.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {
        "generated": now,
        "source": "PubMed (NCBI E-utilities), axes: china[ad] OR chinese[la]",
        "files": [{"name": p.name, "bytes": p.stat().st_size,
                   "sha256": hashlib.sha256(p.read_bytes()).hexdigest()[:16]} for p in paths],
        "stats": st,
        "invalid_lines": bad,
        "kaggle_dataset": meta["id"],
        "build_script": "scripts/build_china_dataset.py",
    }
    mp = Path(args.manifest)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"records": st["records"], "lang": st["lang_counts"], "bad": bad,
                      "stage": str(stage), "kaggle_id": meta["id"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()