"""诊断 JSONL 语料的 UTF-8 编码及 JSON 结构完整性。

只读诊断，不修改原始语料。可用于 T228 语料 manifest 前置检查。
"""
import argparse
import json
import sys
from pathlib import Path

REPLACEMENT_CHAR = "\ufffd"


def _configure_stdout() -> None:
    """让 Windows 控制台尽量以 UTF-8 输出，避免中文变成问号。"""
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, stream_name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def diagnose_file(path: Path, sample_lines: int = 3) -> dict:
    result = {
        "path": str(path),
        "exists": False,
        "size_bytes": None,
        "utf8_strict_ok": True,
        "has_bom": False,
        "total_lines": 0,
        "valid_json_lines": 0,
        "invalid_lines": [],
        "lines_with_replacement_char": [],
        "missing_keys": {"prompt": 0, "response": 0},
        "samples": [],
    }

    if not path.is_file():
        result["exists"] = False
        return result

    result["exists"] = True
    result["size_bytes"] = path.stat().st_size

    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        result["has_bom"] = True

    try:
        text = raw.decode("utf-8", "strict")
    except UnicodeDecodeError as exc:
        result["utf8_strict_ok"] = False
        result["decode_error"] = str(exc)
        # 解码失败时仍用替换模式继续定位可恢复的行，不改原文件。
        text = raw.decode("utf-8", "replace")

    lines = text.splitlines()
    result["total_lines"] = len(lines)

    for idx, line in enumerate(lines, 1):
        if REPLACEMENT_CHAR in line:
            result["lines_with_replacement_char"].append(idx)

        if not line.strip():
            continue

        try:
            obj = json.loads(line)
            result["valid_json_lines"] += 1

            for key in ("prompt", "response"):
                value = obj.get(key)
                if value is None or (isinstance(value, str) and not value.strip()):
                    result["missing_keys"][key] += 1

            if idx <= sample_lines:
                result["samples"].append(
                    {k: str(v)[:80] for k, v in obj.items() if isinstance(v, (str, int, float, bool))}
                )
        except json.JSONDecodeError as exc:
            result["invalid_lines"].append({"line": idx, "error": str(exc)})

    return result


def _expand_paths(raw_paths: list[str]) -> list[Path]:
    paths: list[Path] = []
    seen: set[str] = set()
    for raw in raw_paths:
        if any(ch in raw for ch in "*?["):
            matched = list(Path().glob(raw))
        else:
            matched = [Path(raw)]
        for p in matched:
            key = str(p.resolve())
            if key not in seen:
                seen.add(key)
                paths.append(p)
    return paths


def main(argv=None) -> int:
    _configure_stdout()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("paths", nargs="+", help="JSONL 文件路径或 glob 模式")
    parser.add_argument("--sample-lines", type=int, default=3, help="每个文件抽样打印的前 N 行有效 JSON")
    args = parser.parse_args(argv)

    paths = _expand_paths(args.paths)
    if not paths:
        print("[FAIL] 没有匹配到任何文件")
        return 2

    for path in paths:
        report = diagnose_file(path, sample_lines=args.sample_lines)
        print(json.dumps(report, ensure_ascii=False, indent=2))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
