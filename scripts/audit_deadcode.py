"""死代码扫描（剪枝版）：只看代码与文档目录，跳过 data/、memory/、.git。

口径：模块短名 / 点号全名在其他文件里一次都没出现、且不在入口白名单 → 零引用。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(r"D:\AmikaNG")
SCAN_DIRS = ["amika_ng", "scripts", "tests", "docs", "tools", "packaging", "webui"]
EXTS = {".py", ".md", ".json", ".toml", ".cfg", ".ini", ".txt", ".yml", ".yaml", ".bat", ".cmd", ".ps1", ".iss"}
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv", "venv", "dist", "build", "data", "memory", ".pytest_cache"}
ENTRY_WHITELIST = {
    "__init__", "__main__", "cli", "webui", "serve_super", "pet_assistant", "tray", "live",
    "settings_ui", "gateway", "app", "server", "main", "run", "conftest",
}


def walk_files():
    for d in SCAN_DIRS:
        base = ROOT / d
        if not base.exists():
            continue
        for cur, dirs, files in os.walk(base):
            dirs[:] = [x for x in dirs if x not in SKIP_DIRS]
            for f in files:
                p = Path(cur) / f
                if p.suffix.lower() in EXTS:
                    yield p
    for f in ROOT.glob("*"):
        if f.is_file() and f.suffix.lower() in EXTS:
            yield f


def main() -> int:
    files = list(walk_files())
    py = [p for p in files if p.suffix == ".py"]
    names: dict[str, str] = {}
    for p in py:
        if p.stem in ENTRY_WHITELIST:
            continue
        names[p.stem] = str(p.relative_to(ROOT)).replace("\\", "/")
    pat = re.compile(r"(?<![\w.])(" + "|".join(re.escape(k) for k in sorted(names, key=len, reverse=True)) + r")(?![\w])")

    counts = {k: 0 for k in names}
    sample: dict[str, str] = {}
    for p in files:
        rel = str(p.relative_to(ROOT)).replace("\\", "/")
        try:
            text = p.read_text(encoding="utf-8", errors="ignore")
        except Exception:  # noqa: BLE001
            continue
        for m in set(pat.findall(text)):
            if rel == names[m]:
                continue
            counts[m] += 1
            sample.setdefault(m, rel)

    zero = [names[k] for k in names if counts[k] == 0]
    one = [{"file": names[k], "by": sample.get(k, "")} for k in names if counts[k] == 1]
    out = ROOT / "eval" / "reports" / "deadcode_audit.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"scanned": len(py), "zero_ref": zero, "one_ref": one},
                              ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"扫描 {len(py)} 个 py；零引用 {len(zero)}；仅一处引用 {len(one)} → {out}")
    for r in zero:
        print("  ZERO", r)
    for r in one:
        print("  ONE ", r["file"], "<-", r["by"])
    return 0


if __name__ == "__main__":
    sys.exit(main())