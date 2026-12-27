"""技能包格式合规审计（Agent Skills 标准对齐）——可复跑，不依赖第三方库。

对应报告：docs/team/skills-format-audit-2026-12-26.md
标准要点（agentskills.io / anthropics/skills）：
  一个技能一个目录，根目录必须有 SKILL.md，文件头 YAML frontmatter 至少含 name + description，
  name 建议小写连字符且与父目录同名（严格加载器会校验），资源用相对路径按需加载。

用法：
  python ops/skills_format_audit.py                # 人读表格
  python ops/skills_format_audit.py --json         # 机器可读
  python ops/skills_format_audit.py --only team    # 只审团队技能库

判定口径（分开算，避免用一个数字混掉三件事）：
  root_ok    根目录有 SKILL.md
  meta_ok    frontmatter 有 name 且有 description
  strict_ok  name 与目录名完全一致（大小写敏感）且符合 lowercase-hyphen
合规 = root_ok and meta_ok and strict_ok
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

TEAM_SKILLS = Path(r"C:\Users\Terry\DoubaoWork\AmikaTest\team\skills")
PACK_SKILLS = Path(r"D:\AmikaNG\amika_ng\coding_skills_pack\skills")
CODE_EXT = {".py", ".js", ".ts", ".sh", ".ps1"}
NAME_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "dist", "build"}


def read_frontmatter(p: Path) -> dict:
    """只取 frontmatter 的顶层 key: value（不引入 yaml 依赖）。"""
    try:
        text = p.read_text(encoding="utf-8", errors="ignore")
    except Exception:  # noqa: BLE001
        return {}
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    meta: dict = {}
    for line in text[3:end].splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+)\s*:\s*(.*)$", line)
        if m:
            meta[m.group(1)] = m.group(2).strip()
    return meta


def count_scripts(d: Path) -> int:
    n = 0
    for f in d.rglob("*"):
        if any(part in SKIP_DIRS for part in f.parts):
            continue
        try:
            if f.is_file() and f.suffix.lower() in CODE_EXT:
                n += 1
        except OSError:
            continue
    return n


def audit_one(d: Path) -> dict:
    skill_md = d / "SKILL.md"
    root_ok = skill_md.is_file()
    meta = read_frontmatter(skill_md) if root_ok else {}
    name = meta.get("name", "")
    meta_ok = bool(name) and bool(meta.get("description"))
    strict_ok = (name == d.name) and bool(NAME_RE.match(name or ""))
    dep = ""
    for f in ("package.json", "requirements.txt", "pyproject.toml"):
        if (d / f).is_file():
            dep = f
            break
    return {
        "dir": d.name, "root_ok": root_ok, "meta_ok": meta_ok, "strict_ok": strict_ok,
        "name": name or "—", "keys": list(meta.keys()),
        "scripts": count_scripts(d) if root_ok else 0, "dep": dep or "无",
        "why": ("" if (root_ok and meta_ok and strict_ok) else
                "无根 SKILL.md" if not root_ok else
                "无 frontmatter/缺 name·description" if not meta_ok else
                f"name={name} 与目录 {d.name} 不一致"),
    }


def collect_skills(root: Path) -> list[Path]:
    """技能目录集合：有 SKILL.md 的就是技能；没有的当分类目录，再下探一层。

    coding_skills_pack 是「分类/技能」两级（business/xxx-skill/SKILL.md），
    团队技能库是「技能」一级，所以这里统一处理，不写死层数。
    """
    if not root.is_dir():
        return []
    out: list[Path] = []
    for d in sorted(root.iterdir()):
        if not d.is_dir() or d.name in SKIP_DIRS:
            continue
        if (d / "SKILL.md").is_file():
            out.append(d)
        else:
            out.extend(c for c in sorted(d.iterdir())
                       if c.is_dir() and c.name not in SKIP_DIRS)
    return out


def audit_dir(root: Path) -> list[dict]:
    return [audit_one(d) for d in collect_skills(root)]


def summarize(rows: list[dict]) -> dict:
    ok = [r for r in rows if r["root_ok"] and r["meta_ok"] and r["strict_ok"]]
    return {
        "total": len(rows),
        "root_ok": sum(1 for r in rows if r["root_ok"]),
        "meta_ok": sum(1 for r in rows if r["meta_ok"]),
        "compliant": len(ok),
        "not_compliant": len(rows) - len(ok),
        "bad": [f"{r['dir']}（{r['why']}）" for r in rows if r not in ok],
    }


def print_table(title: str, rows: list[dict]) -> None:
    print(f"\n## {title}（{len(rows)} 个）")
    for r in rows:
        mark = "OK  " if (r["root_ok"] and r["meta_ok"] and r["strict_ok"]) else "BAD "
        print(f"[{mark}] {r['dir']:<26} name={r['name']:<26} keys={len(r['keys']):>2} "
              f"脚本={r['scripts']:>3} 依赖={r['dep']}" + (f" ← {r['why']}" if r["why"] else ""))


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--only", choices=["team", "pack"], default=None)
    a = ap.parse_args(argv)
    out: dict = {}
    if a.only != "pack":
        rows = audit_dir(TEAM_SKILLS)
        out["team"] = {"path": str(TEAM_SKILLS), "rows": rows, **summarize(rows)}
    if a.only != "team":
        rows = audit_dir(PACK_SKILLS)
        out["pack"] = {"path": str(PACK_SKILLS), "rows": rows, **summarize(rows)}
    if a.json:
        print(json.dumps(out, ensure_ascii=False, indent=2))
    else:
        for key, label in (("team", "团队技能库"), ("pack", "仓库 coding_skills_pack")):
            if key in out:
                print_table(f"{label} {out[key]['path']}", out[key]["rows"])
                s = out[key]
                print(f"{key}: total={s['total']} compliant={s['compliant']} "
                      f"not_compliant={s['not_compliant']} root_ok={s['root_ok']} meta_ok={s['meta_ok']}")
                if s["bad"]:
                    print("  不合规：" + "；".join(s["bad"][:12]))
        total = sum(v["total"] for v in out.values())
        comp = sum(v["compliant"] for v in out.values())
        print(f"\n合计：total={total} compliant={comp} not_compliant={total - comp}")
    bad = sum(v["not_compliant"] for v in out.values())
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main(__import__("sys").argv[1:]))