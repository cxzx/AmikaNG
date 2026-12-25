"""凭据扫描与迁移辅助（实验模块）。

原目标路径 ``D:/[凭据].py`` 不在允许落盘目录内，本文件是同一份内容的
允许路径版本：``experiments/credential_migration.py``。

设计约束：
1. 只读扫描，不修改、不移动任何真实凭据文件；
2. 报告中的敏感值一律脱敏（保留前 4 后 4），不落原文；
3. 不读取 team/vault/ 下的凭据内容，只按目录名跳过；
4. 纯标准库，无第三方依赖。
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Iterator, Sequence

MASK_KEEP = 4

PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "[凭据]",
    "<",
    ">",
    "***",
    "xxx",
    "your",
    "example",
    "placeholder",
    "changeme",
    "redacted",
    "todo",
    "dummy",
    "sample",
    "fake",
)

DEFAULT_SUFFIXES: tuple[str, ...] = (
    ".py",
    ".json",
    ".md",
    ".txt",
    ".bat",
    ".ps1",
    ".sh",
    ".cfg",
    ".ini",
    ".yaml",
    ".yml",
    ".env",
)

SKIP_DIR_NAMES: frozenset[str] = frozenset(
    {
        ".git",
        "__pycache__",
        "node_modules",
        "runtime",
        "logs",
        "output",
        "vault",
        ".venv",
        "venv",
        "site-packages",
    }
)

MAX_BYTES = 2 * 1024 * 1024


@dataclass(frozen=True)
class Finding:
    """一条疑似凭据命中记录（值已脱敏）。"""

    source: str
    line: int
    kind: str
    masked: str

    def to_dict(self) -> dict:
        return asdict(self)


_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("github_token", re.compile(r"gh[pousr]_[A-Za-z0-9]{36,}")),
    ("openai_key", re.compile(r"sk-[A-Za-z0-9_\-]{20,}")),
    ("aws_access_key_id", re.compile(r"AKIA[0-9A-Z]{16}")),
    ("slack_token", re.compile(r"xox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("bearer_token", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9\-._~+/]{20,})")),
    (
        "secret_assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret|token|password|passwd|pwd)\b"
            r"\s*[:=]\s*['\"]?([A-Za-z0-9\-._~+/]{12,})"
        ),
    ),
)


def mask_secret(value: str) -> str:
    """把敏感值脱敏成「前 4 + 星号 + 后 4」。"""
    if not value:
        return ""
    if len(value) <= MASK_KEEP * 2:
        return "*" * len(value)
    return value[:MASK_KEEP] + "*" * (len(value) - MASK_KEEP * 2) + value[-MASK_KEEP:]


def is_placeholder(value: str) -> bool:
    """判断是否为占位符/示例值，避免误报。"""
    lowered = value.lower()
    return any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def scan_text(text: str, source: str = "<text>") -> list[Finding]:
    """扫描一段文本，返回脱敏后的命中列表。"""
    findings: list[Finding] = []
    for line_no, line in enumerate(text.splitlines(), start=1):
        for kind, pattern in _PATTERNS:
            for match in pattern.finditer(line):
                value = match.group(1) if match.lastindex else match.group(0)
                if not value or is_placeholder(value):
                    continue
                findings.append(
                    Finding(
                        source=source,
                        line=line_no,
                        kind=kind,
                        masked=mask_secret(value),
                    )
                )
    return findings


def iter_candidate_files(
    roots: Sequence[str | Path],
    suffixes: Sequence[str] = DEFAULT_SUFFIXES,
) -> Iterator[Path]:
    """遍历待扫描文件，跳过依赖/运行时/凭据目录。"""
    allowed = {s.lower() for s in suffixes}
    for root in roots:
        path = Path(root)
        if path.is_file():
            yield path
            continue
        if not path.exists():
            continue
        for child in sorted(path.rglob("*")):
            if not child.is_file():
                continue
            if any(part in SKIP_DIR_NAMES for part in child.parts):
                continue
            if allowed and child.suffix.lower() not in allowed:
                continue
            yield child


def scan_paths(
    roots: Sequence[str | Path],
    suffixes: Sequence[str] = DEFAULT_SUFFIXES,
) -> list[Finding]:
    """扫描文件或目录，返回全部脱敏命中。"""
    findings: list[Finding] = []
    for path in iter_candidate_files(roots, suffixes):
        try:
            if path.stat().st_size > MAX_BYTES:
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        findings.extend(scan_text(text, source=str(path)))
    return findings


def build_report(findings: Sequence[Finding]) -> dict:
    """汇总成可归档的脱敏报告。"""
    by_kind: dict[str, int] = {}
    by_source: dict[str, int] = {}
    for item in findings:
        by_kind[item.kind] = by_kind.get(item.kind, 0) + 1
        by_source[item.source] = by_source.get(item.source, 0) + 1
    return {
        "total": len(findings),
        "by_kind": dict(sorted(by_kind.items())),
        "by_source": dict(sorted(by_source.items())),
        "findings": [item.to_dict() for item in findings],
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="只读扫描仓库中的疑似凭据，输出脱敏报告（不修改任何文件）。"
    )
    parser.add_argument("paths", nargs="*", help="要扫描的文件或目录，默认当前目录")
    parser.add_argument("--json", dest="json_out", default="", help="把脱敏报告写到该 JSON 文件")
    args = parser.parse_args(argv)

    roots = args.paths or ["."]
    report = build_report(scan_paths(roots))

    print(f"[credential-scan] 命中 {report['total']} 处疑似凭据（已脱敏）")
    for kind, count in report["by_kind"].items():
        print(f"  - {kind}: {count}")

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[credential-scan] 报告已写入 {out}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
