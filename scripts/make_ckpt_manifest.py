"""为 data/selfmodel 生成 manifest.json：记录文件 sha256 与 meta.json 内容。

用法:
    python scripts/make_ckpt_manifest.py --dir data/selfmodel
"""
import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HASHED_FILES = ["model.npz", "optimizer.npz", "tokenizer.json", "conversations.jsonl"]


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="data/selfmodel")
    args = ap.parse_args()

    d = Path(args.dir)
    if not d.is_dir():
        print(f"missing dir: {d}", file=sys.stderr)
        return 1

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dir": str(d),
        "files": {},
        "meta": None,
    }

    meta_path = d / "meta.json"
    if meta_path.exists():
        manifest["meta"] = json.loads(meta_path.read_text(encoding="utf-8"))

    for name in HASHED_FILES:
        p = d / name
        if p.exists():
            manifest["files"][name] = {"sha256": sha256(p), "size": p.stat().st_size}
        else:
            manifest["files"][name] = None

    out = d / "manifest.json"
    out.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
