"""法务与合规自检（青龙研发组·执衡维护）。

对 git 跟踪的文件做静态审核，只读、不联网、不改仓库：
  1) 密钥/凭据泄露：明文 sk-、api_key=、password= 等
  2) 身份口径红线：产品身份只能是东方青龙（龙女），不得写成华智冰化身/虚拟学生
  3) AI 生成内容标注：图片/音频资产要有来源与 AI 标注台账
  4) 开源许可：LICENSE 是否存在、依赖清单是否登记
  5) clean-room：源码里出现第三方组织的版权头/包名要人工复核

用法：
    python scripts/legal_check.py            # 全量检查
    python scripts/legal_check.py --json     # 机器可读
退出码：0 无高危问题；1 有高危问题（阻断发布）。
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

SECRET_PATTERNS = [
    ("密钥明文", re.compile(r"sk-[A-Za-z0-9]{16,}")),
    ("api_key 赋值", re.compile(r"api[_-]?key\s*[:=]\s*['\"][A-Za-z0-9\-_]{16,}", re.I)),
    ("password 赋值", re.compile(r"pass(word|wd)?\s*[:=]\s*['\"][^'\"]{6,}", re.I)),
]
# 这些文件名天然是凭据/配置，允许存在但必须被 gitignore，不进版本库
IDENTITY_RED = [
    ("华智冰", re.compile(r"华智冰")),
]
THIRD_PARTY_MARK = re.compile(
    r"Copyright\s*\(c\)[^\n]*(deepseek|google|openai|meta|alibaba|bytedance|microsoft|智谱|zhipu)", re.I)
ASSET_SUFFIX = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".wav", ".mp3", ".mp4", ".webm"}
AI_MARK = re.compile(r"AI\s*生成|AI-generated|AIGC|即梦|Seedream|Seedance", re.I)
TEXT_SUFFIX = {".py", ".md", ".txt", ".json", ".yaml", ".yml", ".toml", ".cfg", ".ini", ".ps1", ".bat", ".html", ".js", ".css"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".venv", "venv", "build", "dist", "data", "runtime"}
# 这两个文件是在「描述规则」而不是「携带版权头」：合规清单里必须能写出反例，
# 自检脚本里必须能写出正则，否则规则不可读。放行，其余文件照旧严格匹配。
RULE_DOCS = {"docs/legal_review.md", "scripts/legal_check.py"}


def tracked_files() -> list[Path]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, timeout=120)
        names = [x for x in out.stdout.splitlines() if x.strip()]
    except Exception:  # noqa: BLE001
        names = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file()]
    files = []
    for n in names:
        p = ROOT / n
        if any(part in SKIP_DIRS for part in p.parts):
            continue
        if p.is_file():
            files.append(p)
    return files


def read_text(p: Path, limit: int = 400_000) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="ignore")[:limit]
    except Exception:  # noqa: BLE001
        return ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()

    files = tracked_files()
    high: list[dict] = []   # 阻断项
    warn: list[dict] = []   # 需人工复核/登记
    info: list[str] = []

    # 1) 密钥泄露
    for p in files:
        if p.suffix.lower() not in TEXT_SUFFIX and p.suffix != "":
            continue
        text = read_text(p)
        for name, pat in SECRET_PATTERNS:
            for m in pat.finditer(text):
                line = text[: m.start()].count("\n") + 1
                # 纯占位符（xxx、your、test、example）不算泄露
                frag = m.group(0).lower()
                if any(k in frag for k in ("xxx", "your", "example", "placeholder", "test-key", "sk-xxx")):
                    continue
                high.append({"type": "secret", "severity": "high", "name": name,
                             "file": str(p.relative_to(ROOT)).replace("\\", "/"), "line": line})

    # 2) 身份口径
    for p in files:
        if p.suffix.lower() not in TEXT_SUFFIX:
            continue
        text = read_text(p)
        for word, pat in IDENTITY_RED:
            for m in pat.finditer(text):
                line = text[: m.start()].count("\n") + 1
                ctx = text[max(0, m.start() - 40): m.start() + 40].replace("\n", " ")
                warn.append({"type": "identity", "severity": "warn", "word": word,
                             "file": str(p.relative_to(ROOT)).replace("\\", "/"), "line": line,
                             "hint": "只允许作“对标方向”表述，不得写成化身/虚拟学生",
                             "context": ctx})

    # 3) AI 资产标注
    assets = [p for p in files if p.suffix.lower() in ASSET_SUFFIX]
    ledger = [p for p in files if p.suffix.lower() in {".md", ".json"} and "asset" in p.name.lower()]
    if assets and not ledger:
        warn.append({"type": "ai_asset", "severity": "warn", "file": "-",
                     "hint": f"仓库有 {len(assets)} 个图片/音视频资产，但没有资产来源与 AI 标注台账（如 docs/asset_ledger.md）"})

    # 4) 许可
    has_license = any(p.name.upper().startswith("LICENSE") for p in files)
    if not has_license:
        warn.append({"type": "license", "severity": "warn", "file": "-",
                     "hint": "仓库根没有 LICENSE 文件，对外发布前必须声明许可"})
    reqs = [p for p in files if p.name.lower().startswith("requirements")]
    for r in reqs:
        info.append(f"依赖清单：{r.relative_to(ROOT)}（{len(read_text(r).splitlines())} 行，第三方依赖许可需登记）")

    # 5) clean-room：第三方版权头
    for p in files:
        if p.suffix.lower() not in TEXT_SUFFIX:
            continue
        for m in THIRD_PARTY_MARK.finditer(read_text(p)):
            rel = str(p.relative_to(ROOT)).replace("\\", "/")
            if rel in RULE_DOCS:
                continue
            line = read_text(p)[: m.start()].count("\n") + 1
            high.append({"type": "cleanroom", "severity": "high",
                         "file": rel, "line": line,
                         "hint": "源码出现第三方组织版权头，必须确认是自研实现（clean-room）不是复制"})

    report = {
        "tracked_files": len(files),
        "assets": len(assets),
        "license_present": has_license,
        "high": high,
        "warn": warn,
        "info": info,
        "verdict": "pass" if not high else "block",
    }
    if a.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if not high else 1

    print(f"法务自检：跟踪文件 {len(files)} 个，资产 {len(assets)} 个，LICENSE={'有' if has_license else '无'}")
    print(f"高危 {len(high)} 项 / 待复核 {len(warn)} 项")
    for h in high:
        print(f"  [阻断] {h['type']} {h.get('name', '')} {h.get('file', '')}:{h.get('line', '')} "
              f"{h.get('hint', '')}")
    for w in warn[:20]:
        print(f"  [复核] {w['type']} {w.get('file', '')}:{w.get('line', '')} {w.get('hint', '')}")
    for i in info:
        print(f"  [信息] {i}")
    print("结论：" + ("通过（无高危）" if not high else "阻断（先处理高危项）"))
    return 0 if not high else 1


if __name__ == "__main__":
    sys.exit(main())