"""把「项目正文 + 医学 OA 摘要（训练侧）」合成一份预训练语料。

不做任何改写、不加模型没见过的内容：只是把两份已落盘的 JSONL 合并去重，
让两阶段训练的预训练阶段能同时看到正文与医学摘要。
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCES = [
    ROOT / "data" / "corpus_bulk" / "passages.jsonl",
    ROOT / "data" / "corpus_papers" / "medical_train.jsonl",
]
OUT_DIR = ROOT / "data" / "corpus_pt_medical"
OUT = OUT_DIR / "passages.jsonl"


def main() -> int:
    seen: set[str] = set()
    rows = []
    per_source = {}
    for src in SOURCES:
        n = 0
        if not src.is_file():
            print("缺少", src)
            continue
        for line in src.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except Exception:  # noqa: BLE001
                continue
            text = str(row.get("text") or row.get("content") or row.get("abstract") or "").strip()
            if len(text) < 60:
                continue
            key = text[:200]
            if key in seen:
                continue
            seen.add(key)
            rows.append({"text": text, "source": src.parent.name})
            n += 1
        per_source[src.parent.name] = n
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    stats = {
        "out": str(OUT.relative_to(ROOT)),
        "passages": len(rows),
        "chars": sum(len(r["text"]) for r in rows),
        "per_source": per_source,
    }
    (OUT_DIR / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(stats, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())