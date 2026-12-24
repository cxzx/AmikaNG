"""把 PubMed 医学语料打包成「可发布」形态：数据卡 + 统计清单 + Kaggle 数据集目录。

用法：
    python scripts/build_medical_dataset.py --src data/medical/en --stage build/kaggle/medical-pubmed-en

产出：
    1. build/kaggle/medical-pubmed-en/            数据集本体（jsonl + README.md + dataset-metadata.json）
    2. docs/datasets/medical_pubmed.manifest.json 无隐私的统计快照，进仓库，便于追踪语料规模变化

设计取舍：
    - 原始语料不进 git（data/ 已忽略），仓库只放「可复现脚本 + 数据卡 + 统计清单」；
    - 数据本体走 Kaggle，避免仓库膨胀、也方便别人直接拿到；
    - 统计快照只记聚合值，不记具体条目，避免把内容带进 git。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

FIELDS = ("pmid", "title", "abstract", "journal", "year", "mesh",
          "lang", "source", "license", "ai_generated", "topic")
REQUIRED = ("pmid", "title", "abstract", "source", "license", "ai_generated")


def load(paths: list[Path]) -> tuple[list[dict], int]:
    """读取并跨文件去重（同一 PMID 可能同时命中多个主题分档）。

    去重必须放在跨文件这一层：单个主题文件内部是干净的，但主题之间会重叠
    （例如一条肿瘤学指南同时属于 clinical_guideline 与 oncology）。
    """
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
                if pid and pid in seen:
                    continue
                seen.add(pid)
                recs.append(r)
    return recs, bad


def stats(recs: list[dict]) -> dict:
    lens = [len(r.get("abstract") or "") for r in recs]
    lens.sort()
    pmids = [r["pmid"] for r in recs]
    dup = len(pmids) - len(set(pmids))
    mesh_cov = sum(1 for r in recs if r.get("mesh"))
    empty_abs = sum(1 for L in lens if L == 0)
    years = Counter(r.get("year") for r in recs if r.get("year"))

    def pct(rank: float) -> int:
        if not lens:
            return 0
        return lens[min(len(lens) - 1, int(rank * (len(lens) - 1)))]

    return {
        "records": len(recs),
        "unique_pmids": len(set(pmids)),
        "duplicate_pmids": dup,
        "topic_counts": dict(Counter(r.get("topic") for r in recs)),
        "journals": len({r.get("journal") for r in recs if r.get("journal")}),
        "mesh_coverage_pct": round(100 * mesh_cov / len(recs), 1) if recs else 0,
        "empty_abstract": empty_abs,
        "abstract_char_p50": pct(0.50),
        "abstract_char_p90": pct(0.90),
        "abstract_char_max": lens[-1] if lens else 0,
        "year_min": min(years) if years else "",
        "year_max": max(years) if years else "",
        "total_abstract_chars": sum(lens),
        "licenses": dict(Counter(r.get("license") for r in recs)),
    }


README_TMPL = """# PubMed 英文医学文摘语料（AmikaNG）

面向中文/英文医学领域训练的**开放元数据 + 摘要**集合，取自 NCBI PubMed 公共接口。

## 内容

- 记录数：**{records}**（唯一 PMID {unique_pmids}，重复 {duplicate_pmids}）
- 主题分档：{topic_line}
- 期刊数：{journals}
- 时间跨度：{year_min} – {year_max}
- MeSH 主题词覆盖率：**{mesh_coverage_pct}%**
- 摘要字符数：p50 = {abstract_char_p50}，p90 = {abstract_char_p90}，最长 = {abstract_char_max}
- 空摘要：{empty_abstract}

## 字段

| 字段 | 说明 |
|---|---|
| `pmid` | PubMed 唯一编号 |
| `title` | 标题 |
| `abstract` | 摘要（纯文本，去标签） |
| `journal` | 期刊名 |
| `year` | 发表年份 |
| `mesh` | MeSH 主题词数组 |
| `lang` | 语言，固定 `en` |
| `source` | 来源，固定 `PubMed` |
| `license` | 许可标记，`NCBI-public-abstract` |
| `ai_generated` | 是否 AI 生成，固定 `false` |
| `topic` | 抓取主题分档 |

## 来源与许可

数据经 NCBI E-utilities（`esearch` / `efetch`）公开接口获取，**仅含元数据与摘要**，不含论文正文、图表与补充材料。
摘要版权归原作者与出版方，这里按学术研究用途的合理引用发布；如需正文请回到 PubMed 或出版方获取授权。
转载/再分发前请自行确认目标用途是否落在合理使用范围内。

## 不能用来做什么

- **不能作为临床诊断或用药依据**；模型输出必须带“非医学建议”声明；
- 不含患者个体数据，也不得把外部病历数据混入本集；
- 不能当作“某疗法有效/无效”的证据来源——摘要只代表作者观点，不代表结论已确立。

## 复现

```bash
python scripts/fetch_pubmed_corpus.py --per-topic 150
python scripts/build_medical_dataset.py --src data/medical/en --stage build/kaggle/medical-pubmed-en
```

抓取端做了三件事：只取摘要、按 PMID 去重、断点续跑（中断不重抓）。

生成时间：{generated}
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="data/medical/en")
    ap.add_argument("--stage", default="build/kaggle/medical-pubmed-en")
    ap.add_argument("--manifest", default="docs/datasets/medical_pubmed.manifest.json")
    ap.add_argument("--slug", default="amika-ng-pubmed-medical-abstracts")
    args = ap.parse_args()

    src = Path(args.src)
    paths = sorted(src.glob("*.jsonl"))
    if not paths:
        raise SystemExit(f"没有找到语料文件：{src}")
    recs, bad = load(paths)
    st = stats(recs)
    now = datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %z")

    stage = Path(args.stage)
    stage.mkdir(parents=True, exist_ok=True)
    for p in paths:
        (stage / p.name).write_bytes(p.read_bytes())

    topic_line = "、".join(f"{k} {v}" for k, v in sorted(st["topic_counts"].items()))
    readme = README_TMPL.format(topic_line=topic_line, generated=now, **st)
    (stage / "README.md").write_text(readme, encoding="utf-8")

    meta = {
        "title": "PubMed Medical Abstracts (EN) — AmikaNG corpus",
        "id": f"terryzhangku/{args.slug}",
        "licenses": [{"name": "other"}],
        "subtitle": f"{st['records']} PubMed abstracts with MeSH, for medical-domain LM training",
        "description": (
            f"PubMed 英文医学文摘语料，共 {st['records']} 条，覆盖 {len(st['topic_counts'])} 个主题分档。"
            "字段：pmid/title/abstract/journal/year/mesh/lang/source/license/ai_generated/topic。"
            "仅含元数据与摘要，不含正文。摘自 NCBI E-utilities 公共接口。"
            "不得用于临床诊断或用药决策。"
        ),
        "resources": [],
    }
    (stage / "dataset-metadata.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")

    manifest = {
        "generated": now,
        "source": "PubMed (NCBI E-utilities)",
        "files": [{"name": p.name, "bytes": p.stat().st_size,
                   "sha256": hashlib.sha256(p.read_bytes()).hexdigest()[:16]} for p in paths],
        "stats": st,
        "invalid_lines": bad,
        "kaggle_dataset": meta["id"],
        "build_script": "scripts/build_medical_dataset.py",
    }
    mp = Path(args.manifest)
    mp.parent.mkdir(parents=True, exist_ok=True)
    mp.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(json.dumps({"records": st["records"], "bad": bad, "stage": str(stage),
                      "manifest": str(mp), "kaggle_id": meta["id"]}, ensure_ascii=False))


if __name__ == "__main__":
    main()