"""为自训练 ckpt 目录生成 manifest（SHA256 校验清单）。

扫描 ckpt 目录下的全部文件（model/optimizer/tokenizer/meta 等），
逐个计算 SHA256、大小与修改时间，并把 meta.json 中的关键训练信息
（参数量、steps、train/val loss 等）一并写入 manifest.json，
用于 ckpt 归因与完整性校验（T226）。

用法:
    python scripts/make_ckpt_manifest.py [ckpt_dir] [--out manifest.json]
默认 ckpt_dir = <仓库根>/data/selfmodel。
"""

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CKPT_DIR = REPO_ROOT / "data" / "selfmodel"

HASH_CHUNK = 1 << 20  # 1 MiB

# meta.json 中关心的训练信息键（命中才收录，避免整份塞入）
META_KEYS = (
    "steps", "step", "params", "n_params", "param_count",
    "train_loss", "val_loss", "loss",
    "model", "arch", "created", "updated",
)


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            chunk = f.read(HASH_CHUNK)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def file_entry(path: Path) -> dict:
    st = path.stat()
    return {
        "name": path.name,
        "sha256": sha256_of(path),
        "bytes": st.st_size,
        "mtime_utc": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
    }


def read_meta(ckpt_dir: Path) -> dict:
    meta_path = ckpt_dir / "meta.json"
    if not meta_path.exists():
        return {"_note": "meta.json 不存在"}
    try:
        raw = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {"_error": f"meta.json 解析失败: {exc}"}
    picked = {k: raw[k] for k in META_KEYS if k in raw}
    if not picked:
        picked = {"_raw_keys": sorted(raw.keys())}
    return picked


def build_manifest(ckpt_dir: Path) -> dict:
    files = sorted(
        p for p in ckpt_dir.iterdir()
        if p.is_file() and p.name != "manifest.json"
    )
    return {
        "generated_at": datetime.now(tz=timezone.utc).isoformat(),
        "ckpt_dir": str(ckpt_dir),
        "meta": read_meta(ckpt_dir),
        "files": [file_entry(p) for p in files],
    }


def atomic_write_json(path: Path, obj: dict) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="生成 ckpt manifest（SHA256）")
    ap.add_argument("ckpt_dir", nargs="?", default=str(DEFAULT_CKPT_DIR))
    ap.add_argument("--out", default=None,
                    help="manifest 输出路径，默认 <ckpt_dir>/manifest.json")
    args = ap.parse_args(argv)

    ckpt_dir = Path(args.ckpt_dir)
    if not ckpt_dir.is_dir():
        print(f"[manifest] 目录不存在: {ckpt_dir}", file=sys.stderr)
        return 2

    manifest = build_manifest(ckpt_dir)
    out_path = Path(args.out) if args.out else ckpt_dir / "manifest.json"
    atomic_write_json(out_path, manifest)

    print(f"[manifest] 写入 {out_path}")
    for f in manifest["files"]:
        print(f"  {f['name']:<24} {f['bytes']:>12,} B  sha256={f['sha256'][:16]}…")
    meta = manifest["meta"]
    if meta:
        print(f"  meta: {json.dumps(meta, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
