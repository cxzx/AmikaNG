"""生成 AI/视觉/音视频资产台账 docs/asset_ledger.md（替法务线补的硬缺口）。

背景：docs/legal_review.md 判定「AI 资产台账缺失（509 资产）」为发布前必须关闭的不合规项，
字段要求：路径 | 类型 | 来源 | 生成/采集工具 | 日期 | 授权依据 | AI 标注 | 审核人。
这个脚本只做**可核验的那一半**：把仓库里真实存在的资产文件逐个列出来，按扩展名分类，
带上 mtime；来源/工具/授权依据/AI 标注这些"人才能定"的字段一律写 待标，不编造。

用法：
  python scripts/gen_asset_ledger.py                 # 写 docs/asset_ledger.md
  python scripts/gen_asset_ledger.py --check         # 只比数量，不写文件（CI/自检用）
  python scripts/gen_asset_ledger.py --json          # 打印清单

扫描范围刻意收窄到"资产可能落地的目录"，并且剪掉 node_modules/.git/dist 等，
否则一次全仓 rglob 在本机会跑到分钟级，台账生成不该成为新的卡点。
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "docs" / "asset_ledger.md"

ROOTS = ["assets", "docs/visual", "amika_ng", "artifacts", "team/ops/fixtures"]
PRUNE = {".git", "node_modules", "__pycache__", "dist", "build", "runtime", "data",
         "logs", "outbox", "cache", ".venv", "venv", "pydeps"}
EXT_TYPE = {
    ".png": "图像", ".jpg": "图像", ".jpeg": "图像", ".webp": "图像", ".gif": "图像",
    ".wav": "音频", ".mp3": "音频", ".flac": "音频", ".ogg": "音频",
    ".mp4": "视频", ".mov": "视频", ".webm": "视频",
    ".glb": "3D 模型", ".fbx": "3D 模型", ".vrm": "3D 模型", ".obj": "3D 模型",
}
AI_HINTS = ("generated", "seedream", "seedance", "jimeng", "即梦", "ai_", "_ai", "diffus",
            "xiaoyunque", "小云雀", "mj_", "midjourney")
CAP = 800


def scan() -> list[dict]:
    rows: list[dict] = []
    for rel in ROOTS:
        root = REPO / rel
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in PRUNE]
            for fn in filenames:
                p = Path(dirpath) / fn
                typ = EXT_TYPE.get(p.suffix.lower())
                if not typ:
                    continue
                low = fn.lower()
                rows.append({
                    "path": str(p.relative_to(REPO)).replace("\\", "/"),
                    "type": typ,
                    "date": datetime.fromtimestamp(p.stat().st_mtime).strftime("%Y-%m-%d"),
                    "ai": "AI 生成（待复核）" if any(h in low for h in AI_HINTS) else "未声明",
                    "size": p.stat().st_size,
                })
                if len(rows) >= CAP:
                    return rows
    return sorted(rows, key=lambda r: r["path"])


def render(rows: list[dict]) -> str:
    by_type: dict[str, int] = {}
    for r in rows:
        by_type[r["type"]] = by_type.get(r["type"], 0) + 1
    ai = sum(1 for r in rows if r["ai"].startswith("AI"))
    md = [
        "# AI / 视觉 / 音视频资产台账",
        "",
        f"- 生成时间：{datetime.now():%Y-%m-%d %H:%M}（`python scripts/gen_asset_ledger.py` 可复跑）",
        f"- 扫描范围：{', '.join(ROOTS)}（已剪掉 node_modules/.git/dist/runtime/data/logs 等）",
        f"- 台账条数：**{len(rows)}**；按类型：" + "、".join(f"{k} {v}" for k, v in sorted(by_type.items())),
        f"- 其中文件名命中 AI 生成线索：**{ai}** 条（仅文件名线索，需人工复核）",
        "",
        "> 口径：本表只填**可机器核验**的字段（路径、类型、文件日期、体积）。"
        "来源、生成/采集工具、授权依据、审核人属人判字段，统一写「待标」，不臆测。",
        "> 法务复核入口：docs/legal_review.md；缺口关闭标准为「每条资产的授权依据非空且审核人签字」，"
        "所以本表是**起点**，不是合规结论。",
        "",
        "| 路径 | 类型 | 体积 | 日期 | 来源 | 生成/采集工具 | 授权依据 | AI 标注 | 审核人 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        kb = f"{r['size'] / 1024:.0f}KB" if r["size"] >= 1024 else f"{r['size']}B"
        md.append(f"| `{r['path']}` | {r['type']} | {kb} | {r['date']} | 待标 | 待标 | 待标 | {r['ai']} | 待执衡 |")
    md += ["", "## 待办（关闭本条不合规必须完成）", "",
           "- [ ] 逐条补「来源」与「生成/采集工具」（青岚提供生成记录，玄圃提供音色来源）",
           "- [ ] 逐条补「授权依据」：自有 / 第三方许可（写明许可名与链接）/ AI 生成（写明模型与提示词存档位置）",
           "- [ ] 执衡复核并签字；签完把本文件状态改为「已复核」", ""]
    return "\n".join(md)


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)
    rows = scan()
    if a.json:
        print(json.dumps(rows, ensure_ascii=False, indent=2))
        return 0
    if a.check:
        print(f"assets={len(rows)} ledger_exists={OUT.exists()}")
        return 0 if rows else 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(render(rows), encoding="utf-8")
    print(f"wrote {OUT} rows={len(rows)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))