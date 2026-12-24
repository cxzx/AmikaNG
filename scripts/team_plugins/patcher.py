"""补丁式改码（解决"整份重写"的致命短板）。

问题实证：T140 让模型整份输出两个文件，第二个文件的行被粘到第一个文件末尾，
落盘后 `SyntaxError: self.assertIsNot(third, second  def test_...`，3 轮全废。
整份重写的 token 成本也高：改一行要重发整个文件。

做法：模型给 ```patch:相对路径 的 unified diff，这里按上下文行定位并应用；
落盘前先 ast.parse（.py）门禁，失败整批回滚。上下文对不上就报"第几行没匹配"，
让模型自己重给，而不是写出半截文件。
"""

from __future__ import annotations

import ast
import re
import shutil
from pathlib import Path

HUNK = re.compile(r"^@@\s*-(\d+)(?:,(\d+))?\s*\+(\d+)(?:,(\d+))?\s*@@(.*)$")
FENCE = re.compile(r"```patch:([^\n`]+)\n(.*?)```", re.S)


def parse_diff(diff_text: str) -> list[dict]:
    """把 unified diff 解析成 hunk 列表。"""
    hunks: list[dict] = []
    cur: dict | None = None
    for raw in diff_text.splitlines():
        m = HUNK.match(raw)
        if m:
            cur = {"old_start": int(m.group(1)), "new_start": int(m.group(3)),
                   "lines": [], "header": (m.group(5) or "").strip()}
            hunks.append(cur)
            continue
        if cur is None:
            continue
        if raw.startswith(("---", "+++", "diff ", "index ")):
            continue
        if raw[:1] in (" ", "-", "+"):
            cur["lines"].append(raw)
        elif raw == "":
            cur["lines"].append(" ")
        elif raw.startswith("\\"):   # \ No newline at end of file
            continue
    return hunks


def _block(hunk: dict, sign: str) -> list[str]:
    out = []
    for ln in hunk["lines"]:
        if ln[:1] == sign:
            out.append(ln[1:])
        elif ln[:1] == " ":
            out.append(ln[1:])
    return out


def _old_lines(hunk: dict) -> list[str]:
    return [ln[1:] for ln in hunk["lines"] if ln[:1] in (" ", "-")]


def _new_lines(hunk: dict) -> list[str]:
    return [ln[1:] for ln in hunk["lines"] if ln[:1] in (" ", "+")]


def apply_hunks(original: str, hunks: list[dict]) -> tuple[str, int]:
    lines = original.splitlines()
    offset = 0          # 已应用改动造成的行号漂移
    applied = 0
    for h in hunks:
        old = _old_lines(h)
        new = _new_lines(h)
        guess = max(0, h["old_start"] - 1 + offset)
        pos = _find(lines, old, guess)
        if pos < 0:
            raise ValueError(
                f"补丁第 {h['old_start']} 行附近上下文没匹配上：期望 "
                f"{old[0][:60] if old else '(空)'!r}；文件实际 "
                f"{lines[guess][:60] if guess < len(lines) else '(越界)'!r}")
        lines[pos:pos + len(old)] = new
        offset += len(new) - len(old)
        applied += 1
    tail = "\n" if original.endswith("\n") else ""
    return "\n".join(lines) + tail, applied


def _find(lines: list[str], old: list[str], guess: int) -> int:
    """先按行号猜位置，再上下 ±80 行找唯一匹配。"""
    if not old:
        return min(guess, len(lines))
    norm = [s.rstrip() for s in old]
    hay = [s.rstrip() for s in lines]

    def eq(i: int) -> bool:
        return hay[i:i + len(norm)] == norm

    if guess + len(norm) <= len(lines) and eq(guess):
        return guess
    span = range(0, len(lines) - len(norm) + 1)
    near = [i for i in span if abs(i - guess) <= 80 and eq(i)]
    if near:
        return min(near, key=lambda i: abs(i - guess))
    far = [i for i in span if eq(i)]
    return far[0] if len(far) == 1 else -1


def apply_patch_text(text: str, root: str | Path, backup_dir: str | Path | None = None) -> dict:
    """从模型回复里抽 ```patch:path 围栏并全部应用；任一失败整批回滚。"""
    root = Path(root)
    blocks = FENCE.findall(text or "")
    if not blocks:
        raise ValueError("回复里没有 ```patch: 围栏")
    done: list[dict] = []
    backups: dict[Path, str | None] = {}
    try:
        for rel, diff in blocks:
            rel = rel.strip()
            target = (root / rel).resolve()
            if root.resolve() not in target.parents:
                raise ValueError(f"越界路径：{rel}")
            original = target.read_text(encoding="utf-8") if target.exists() else ""
            backups.setdefault(target, original if target.exists() else None)
            hunks = parse_diff(diff)
            if not hunks:
                raise ValueError(f"{rel}：diff 里没有 @@ 块")
            merged, n = apply_hunks(original, hunks)
            if target.suffix == ".py":
                try:
                    ast.parse(merged)
                except SyntaxError as exc:
                    raise ValueError(f"{rel} 补丁后语法错误：{exc}") from exc
            done.append({"path": target, "body": merged, "hunks": n})
        # 全部通过才落盘
        for d in done:
            d["path"].parent.mkdir(parents=True, exist_ok=True)
            d["path"].write_text(d["body"], encoding="utf-8")
    except Exception:
        for p, old in backups.items():
            try:
                if old is None:
                    p.unlink(missing_ok=True)
                else:
                    p.write_text(old, encoding="utf-8")
            except OSError:
                pass
        raise
    if backup_dir:
        bd = Path(backup_dir)
        bd.mkdir(parents=True, exist_ok=True)
        for p, old in backups.items():
            if old is not None:
                dst = bd / (p.name + ".orig")
                shutil.copyfile(p, dst) if False else dst.write_text(old, encoding="utf-8")
    return {"files": [str(d["path"].relative_to(root)) for d in done],
            "hunks": sum(d["hunks"] for d in done),
            "bytes": sum(len(d["body"].encode("utf-8")) for d in done)}